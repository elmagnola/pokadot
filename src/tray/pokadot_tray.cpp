// Minimal KDE system tray process for pokadot: StatusNotifierItem + dbusmenu.
// Built by scripts/build-tray.sh; no Python or GLib is needed at runtime.

#include "tray_icons.h"

#include <dbus/dbus.h>

#include <algorithm>
#include <cerrno>
#include <ctime>
#include <cstdarg>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <fstream>
#include <string>
#include <vector>

#include <csignal>
#include <fcntl.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

namespace {

constexpr const char *SNI_NAME = "org.kde.StatusNotifierItem";
constexpr const char *SNI_PATH = "/StatusNotifierItem";
constexpr const char *MENU_NAME = "com.canonical.dbusmenu";
constexpr const char *MENU_PATH = "/MenuBar";
constexpr const char *WATCHER_NAME = "org.kde.StatusNotifierWatcher";
constexpr const char *WATCHER_PATH = "/StatusNotifierWatcher";
constexpr const char *PROPERTIES_NAME = "org.freedesktop.DBus.Properties";
constexpr const char *DBUS_NAME = "org.freedesktop.DBus";
constexpr int MENU_ENABLED = 1;
constexpr int MENU_SEPARATOR_ONE = 2;
constexpr int MENU_OPEN_DECK = 3;
constexpr int MENU_OPEN_CONFIG = 4;
constexpr int MENU_SEPARATOR_TWO = 5;
constexpr int MENU_EXIT = 6;
constexpr int MENU_ITEMS[] = {
    MENU_ENABLED, MENU_SEPARATOR_ONE, MENU_OPEN_DECK,
    MENU_OPEN_CONFIG, MENU_SEPARATOR_TWO, MENU_EXIT,
};
constexpr int CONFIG_POLL_MS = 1000;
constexpr int STATE_POLL_MS = 2000;
constexpr int REGISTRATION_RETRY_MS = 5000;
constexpr int DISPATCH_TIMEOUT_MS = 100;
constexpr int SYSTEMCTL_TIMEOUT_SECONDS = 4;
constexpr int TOGGLE_TIMEOUT_SECONDS = 30;
constexpr const char *CORE_UNITS[] = {"pokadot.service", "pokadot-tunnel.service"};

volatile sig_atomic_t g_quit = 0;

void on_signal(int) { g_quit = 1; }

long now_ms() {
  timespec ts{};
  clock_gettime(CLOCK_MONOTONIC, &ts);
  return static_cast<long>(ts.tv_sec) * 1000 + ts.tv_nsec / 1000000;
}

void log_line(const char *level, const char *format, ...) {
  time_t now = time(nullptr);
  tm local{};
  localtime_r(&now, &local);
  char stamp[32];
  strftime(stamp, sizeof(stamp), "%Y-%m-%d %H:%M:%S", &local);
  fprintf(stderr, "%s %s [%d] ", stamp, level, static_cast<int>(getpid()));
  va_list args;
  va_start(args, format);
  vfprintf(stderr, format, args);
  va_end(args);
  fputc('\n', stderr);
}

#define LOG_INFO(...) log_line("INFO", __VA_ARGS__)
#define LOG_WARN(...) log_line("WARNING", __VA_ARGS__)
#define LOG_ERROR(...) log_line("ERROR", __VA_ARGS__)

std::string trim(const std::string &value) {
  size_t begin = value.find_first_not_of(" \t\r\n");
  if (begin == std::string::npos) return {};
  size_t end = value.find_last_not_of(" \t\r\n");
  return value.substr(begin, end - begin + 1);
}

std::string strip_comment(const std::string &line) {
  char quote = 0;
  for (size_t i = 0; i < line.size(); ++i) {
    char c = line[i];
    if (quote) {
      if (c == quote && (i == 0 || line[i - 1] != '\\')) quote = 0;
    } else if (c == '"' || c == '\'') {
      quote = c;
    } else if (c == '#') {
      return line.substr(0, i);
    }
  }
  return line;
}

struct TrayConfig {
  int port = 8765;
  bool enabled = true;
};

bool load_tray_config(const std::string &dir, TrayConfig &out) {
  std::ifstream file(dir + "/config.toml");
  if (!file) return false;
  std::string section;
  std::string line;
  bool got_port = false;
  bool got_enabled = false;
  int port = 0;
  bool enabled = false;
  while (std::getline(file, line)) {
    line = trim(strip_comment(line));
    if (line.empty()) continue;
    if (line.front() == '[') {
      size_t close = line.find(']');
      if (close == std::string::npos) continue;
      section = trim(line.substr(1, close - 1));
      if (!section.empty() && section.front() == '[') section.erase(0, 1);
      continue;
    }
    size_t equals = line.find('=');
    if (equals == std::string::npos) continue;
    std::string key = trim(line.substr(0, equals));
    std::string value = trim(line.substr(equals + 1));
    if (section == "server" && key == "port") {
      char *end = nullptr;
      long parsed = strtol(value.c_str(), &end, 10);
      if (end == value.c_str() || *trim(end).c_str() != '\0') continue;
      port = static_cast<int>(parsed);
      got_port = true;
    } else if (section == "tray" && key == "enabled") {
      if (value == "true" || value == "false") {
        enabled = value == "true";
        got_enabled = true;
      }
    }
  }
  if (!got_port || !got_enabled || port <= 0 || port > 65535) return false;
  out = {port, enabled};
  return true;
}

uint64_t config_stamp(const std::string &dir) {
  struct stat info{};
  if (stat((dir + "/config.toml").c_str(), &info) != 0) return 0;
  return static_cast<uint64_t>(info.st_mtim.tv_sec) * 1000000000ULL + info.st_mtim.tv_nsec;
}

std::string config_dir_from_args(int argc, char **argv) {
  const char *override = getenv("pokadot_CONFIG_DIR");
  if (!override || !*override) override = getenv("POKADOT_CONFIG_DIR");
  std::string dir = (override && *override) ? override : std::string(getenv("HOME") ? getenv("HOME") : "") + "/.config/pokadot";
  if (!dir.empty() && dir.front() == '~') {
    const char *home = getenv("HOME");
    dir = (home ? home : "") + dir.substr(1);
  }
  for (int i = 1; i < argc; ++i) {
    std::string arg = argv[i];
    if (arg == "--config-dir" && i + 1 < argc) {
      dir = argv[++i];
    } else if (arg.rfind("--config-dir=", 0) == 0) {
      dir = arg.substr(strlen("--config-dir="));
    } else if (arg == "-h" || arg == "--help") {
      printf("usage: pokadot-tray [--config-dir PATH] [--log-level LEVEL]\n");
      exit(0);
    }
  }
  if (!dir.empty() && dir.front() == '~') {
    const char *home = getenv("HOME");
    dir = (home ? home : "") + dir.substr(1);
  }
  return dir;
}

struct AppState {
  DBusConnection *connection = nullptr;
  std::string config_dir;
  std::string service_name;
  TrayConfig config;
  uint64_t config_mtime = 0;
  bool core_on = false;
  bool toggling = false;
  pid_t toggle_pid = -1;
  unsigned revision = 1;
  long next_config_poll = 0;
  long next_state_poll = 0;
  long register_retry_at = 0;
  bool register_pending = false;
};

bool run_quiet(const char *const argv[]) {
  pid_t pid = fork();
  if (pid < 0) return false;
  if (pid == 0) {
    int null = open("/dev/null", O_RDWR);
    if (null >= 0) {
      dup2(null, STDIN_FILENO);
      dup2(null, STDOUT_FILENO);
      dup2(null, STDERR_FILENO);
      if (null > STDERR_FILENO) close(null);
    }
    execvp(argv[0], const_cast<char *const *>(argv));
    _exit(127);
  }
  int status = 0;
  while (waitpid(pid, &status, 0) < 0 && errno == EINTR) {
  }
  return WIFEXITED(status) && WEXITSTATUS(status) == 0;
}

void spawn_detached(const char *const argv[]) {
  pid_t pid = fork();
  if (pid < 0) return;
  if (pid == 0) {
    setsid();
    int null = open("/dev/null", O_RDWR);
    if (null >= 0) {
      dup2(null, STDIN_FILENO);
      dup2(null, STDOUT_FILENO);
      dup2(null, STDERR_FILENO);
      if (null > STDERR_FILENO) close(null);
    }
    execvp(argv[0], const_cast<char *const *>(argv));
    _exit(127);
  }
  int status = 0;
  while (waitpid(pid, &status, 0) < 0 && errno == EINTR) {
  }
}

bool unit_on(const char *unit) {
  const char *enabled[] = {"systemctl", "--user", "is-enabled", "--quiet", unit, nullptr};
  const char *active[] = {"systemctl", "--user", "is-active", "--quiet", unit, nullptr};
  return run_quiet(enabled) && run_quiet(active);
}

bool core_units_on() {
  for (const char *unit : CORE_UNITS) {
    if (!unit_on(unit)) return false;
  }
  return true;
}

void open_target(const std::string &target) {
  const char *argv[] = {"xdg-open", target.c_str(), nullptr};
  spawn_detached(argv);
}

void send_signal(AppState &app, const char *path, const char *iface, const char *name,
                 const char *signature, std::function<void(DBusMessageIter &)> fill) {
  DBusMessage *message = dbus_message_new_signal(path, iface, name);
  if (!message) return;
  if (signature && *signature) {
    DBusMessageIter args;
    dbus_message_iter_init_append(message, &args);
    fill(args);
  }
  dbus_connection_send(app.connection, message, nullptr);
  dbus_message_unref(message);
  dbus_connection_flush(app.connection);
}

void refresh_menu(AppState &app) {
  ++app.revision;
  unsigned revision = app.revision;
  int parent = 0;
  send_signal(app, MENU_PATH, MENU_NAME, "LayoutUpdated", "ui", [&](DBusMessageIter &args) {
    dbus_message_iter_append_basic(&args, DBUS_TYPE_UINT32, &revision);
    dbus_message_iter_append_basic(&args, DBUS_TYPE_INT32, &parent);
  });
}

void send_error(AppState &app, DBusMessage *message, const char *name, const char *text) {
  DBusMessage *reply = dbus_message_new_error(message, name, text);
  if (reply) {
    dbus_connection_send(app.connection, reply, nullptr);
    dbus_message_unref(reply);
  }
}

template <typename F>
void append_variant(DBusMessageIter *iter, const char *signature, F fill) {
  DBusMessageIter variant;
  dbus_message_iter_open_container(iter, DBUS_TYPE_VARIANT, signature, &variant);
  fill(variant);
  dbus_message_iter_close_container(iter, &variant);
}

void append_pixmaps(DBusMessageIter *iter) {
  DBusMessageIter array;
  dbus_message_iter_open_container(iter, DBUS_TYPE_ARRAY, "(iiay)", &array);
  for (int index = 0; index < TRAY_ICON_COUNT; ++index) {
    DBusMessageIter pixmap;
    dbus_message_iter_open_container(&array, DBUS_TYPE_STRUCT, nullptr, &pixmap);
    dbus_message_iter_append_basic(&pixmap, DBUS_TYPE_INT32, &TRAY_ICONS[index].width);
    dbus_message_iter_append_basic(&pixmap, DBUS_TYPE_INT32, &TRAY_ICONS[index].height);
    DBusMessageIter bytes;
    dbus_message_iter_open_container(&pixmap, DBUS_TYPE_ARRAY, "y", &bytes);
    int length = TRAY_ICONS[index].width * TRAY_ICONS[index].height * 4;
    const uint8_t *pixels = TRAY_ICONS[index].pixels;
    dbus_message_iter_append_fixed_array(&bytes, DBUS_TYPE_BYTE, &pixels, length);
    dbus_message_iter_close_container(&pixmap, &bytes);
    dbus_message_iter_close_container(&array, &pixmap);
  }
  dbus_message_iter_close_container(iter, &array);
}

struct Prop {
  const char *name;
  const char *signature;
  std::function<void(DBusMessageIter *)> append;
};

void append_str(DBusMessageIter *iter, const char *value) {
  dbus_message_iter_append_basic(iter, DBUS_TYPE_STRING, &value);
}

void append_bool(DBusMessageIter *iter, bool value) {
  dbus_bool_t raw = value ? TRUE : FALSE;
  dbus_message_iter_append_basic(iter, DBUS_TYPE_BOOLEAN, &raw);
}

void append_i32(DBusMessageIter *iter, dbus_int32_t value) {
  dbus_message_iter_append_basic(iter, DBUS_TYPE_INT32, &value);
}

std::vector<Prop> sni_properties(const AppState &app) {
  std::vector<Prop> props;
  props.push_back({"Category", "s", [](DBusMessageIter *it) { append_str(it, "ApplicationStatus"); }});
  props.push_back({"Id", "s", [](DBusMessageIter *it) { append_str(it, "pokadot"); }});
  props.push_back({"Title", "s", [](DBusMessageIter *it) { append_str(it, "pokadot"); }});
  props.push_back({"Status", "s", [enabled = app.config.enabled](DBusMessageIter *it) {
                     append_str(it, enabled ? "Active" : "Passive");
                   }});
  props.push_back({"WindowId", "i", [](DBusMessageIter *it) { append_i32(it, 0); }});
  props.push_back({"IconThemePath", "s", [](DBusMessageIter *it) { append_str(it, ""); }});
  props.push_back({"IconName", "s", [](DBusMessageIter *it) { append_str(it, ""); }});
  props.push_back({"IconPixmap", "a(iiay)", append_pixmaps});
  props.push_back({"OverlayIconName", "s", [](DBusMessageIter *it) { append_str(it, ""); }});
  props.push_back({"OverlayIconPixmap", "a(iiay)", [](DBusMessageIter *it) {
                     DBusMessageIter array;
                     dbus_message_iter_open_container(it, DBUS_TYPE_ARRAY, "(iiay)", &array);
                     dbus_message_iter_close_container(it, &array);
                   }});
  props.push_back({"AttentionIconName", "s", [](DBusMessageIter *it) { append_str(it, ""); }});
  props.push_back({"AttentionIconPixmap", "a(iiay)", [](DBusMessageIter *it) {
                     DBusMessageIter array;
                     dbus_message_iter_open_container(it, DBUS_TYPE_ARRAY, "(iiay)", &array);
                     dbus_message_iter_close_container(it, &array);
                   }});
  props.push_back({"AttentionMovieName", "s", [](DBusMessageIter *it) { append_str(it, ""); }});
  props.push_back({"ToolTip", "(sa(iiay)ss)", [](DBusMessageIter *it) {
                     DBusMessageIter structure;
                     dbus_message_iter_open_container(it, DBUS_TYPE_STRUCT, nullptr, &structure);
                     append_str(&structure, "pokadot");
                     DBusMessageIter array;
                     dbus_message_iter_open_container(&structure, DBUS_TYPE_ARRAY, "(iiay)", &array);
                     dbus_message_iter_close_container(&structure, &array);
                     append_str(&structure, "pokadot");
                     append_str(&structure, "Button panel");
                     dbus_message_iter_close_container(it, &structure);
                   }});
  props.push_back({"ItemIsMenu", "b", [](DBusMessageIter *it) { append_bool(it, false); }});
  props.push_back({"Menu", "o", [](DBusMessageIter *it) {
                     const char *path = MENU_PATH;
                     dbus_message_iter_append_basic(it, DBUS_TYPE_OBJECT_PATH, &path);
                   }});
  return props;
}

bool is_separator(int id) { return id == MENU_SEPARATOR_ONE || id == MENU_SEPARATOR_TWO; }

std::vector<Prop> menu_properties(int id, const AppState &app) {
  std::vector<Prop> props;
  if (id == 0) {
    props.push_back({"children-display", "s", [](DBusMessageIter *it) { append_str(it, "submenu"); }});
    return props;
  }
  if (is_separator(id)) {
    props.push_back({"type", "s", [](DBusMessageIter *it) { append_str(it, "separator"); }});
    props.push_back({"visible", "b", [](DBusMessageIter *it) { append_bool(it, true); }});
    return props;
  }
  if (id == MENU_ENABLED) {
    props.push_back({"label", "s", [](DBusMessageIter *it) { append_str(it, "Enabled"); }});
    props.push_back({"enabled", "b", [toggling = app.toggling](DBusMessageIter *it) { append_bool(it, !toggling); }});
  } else {
    const char *label = id == MENU_OPEN_DECK ? "Open deck"
                        : id == MENU_OPEN_CONFIG ? "Open config"
                        : id == MENU_EXIT ? "Exit" : "";
    props.push_back({"label", "s", [label](DBusMessageIter *it) { append_str(it, label); }});
    props.push_back({"enabled", "b", [](DBusMessageIter *it) { append_bool(it, true); }});
  }
  props.push_back({"visible", "b", [](DBusMessageIter *it) { append_bool(it, true); }});
  props.push_back({"type", "s", [](DBusMessageIter *it) { append_str(it, "standard"); }});
  if (id == MENU_ENABLED) {
    props.push_back({"toggle-type", "s", [](DBusMessageIter *it) { append_str(it, "check"); }});
    props.push_back({"toggle-state", "i", [on = app.core_on](DBusMessageIter *it) { append_i32(it, on ? 1 : 0); }});
  }
  return props;
}

void append_properties_dict(DBusMessageIter *iter, const std::vector<Prop> &props) {
  for (const Prop &prop : props) {
    DBusMessageIter entry;
    dbus_message_iter_open_container(iter, DBUS_TYPE_DICT_ENTRY, nullptr, &entry);
    dbus_message_iter_append_basic(&entry, DBUS_TYPE_STRING, &prop.name);
    append_variant(&entry, prop.signature, [&](DBusMessageIter &variant) { prop.append(&variant); });
    dbus_message_iter_close_container(iter, &entry);
  }
}

void append_menu_item(DBusMessageIter *iter, int id, const AppState &app, bool with_children) {
  DBusMessageIter structure;
  dbus_message_iter_open_container(iter, DBUS_TYPE_STRUCT, nullptr, &structure);
  dbus_message_iter_append_basic(&structure, DBUS_TYPE_INT32, &id);
  DBusMessageIter dict;
  dbus_message_iter_open_container(&structure, DBUS_TYPE_ARRAY, "{sv}", &dict);
  append_properties_dict(&dict, menu_properties(id, app));
  dbus_message_iter_close_container(&structure, &dict);
  DBusMessageIter children;
  dbus_message_iter_open_container(&structure, DBUS_TYPE_ARRAY, "v", &children);
  if (with_children) {
    for (int child : MENU_ITEMS) {
      append_variant(&children, "(ia{sv}av)", [&](DBusMessageIter &variant) {
        append_menu_item(&variant, child, app, false);
      });
    }
  }
  dbus_message_iter_close_container(&structure, &children);
  dbus_message_iter_close_container(iter, &structure);
}

bool next_arg(DBusMessageIter *iter, const char **text) {
  if (dbus_message_iter_get_arg_type(iter) != DBUS_TYPE_STRING) return false;
  dbus_message_iter_get_basic(iter, text);
  dbus_message_iter_next(iter);
  return true;
}

bool next_arg(DBusMessageIter *iter, dbus_int32_t *number) {
  if (dbus_message_iter_get_arg_type(iter) != DBUS_TYPE_INT32) return false;
  dbus_message_iter_get_basic(iter, number);
  dbus_message_iter_next(iter);
  return true;
}

bool handle_properties(AppState &app, DBusMessage *message, DBusMessageIter *args,
                       const std::vector<Prop> &props, DBusMessageIter &reply) {
  const char *interface = nullptr;
  const char *name = nullptr;
  if (!next_arg(args, &interface) || !next_arg(args, &name)) {
    send_error(app, message, "org.freedesktop.DBus.Error.InvalidArgs", "expected interface and property");
    return false;
  }
  auto found = std::find_if(props.begin(), props.end(), [&](const Prop &prop) {
    return std::strcmp(prop.name, name) == 0;
  });
  if (found == props.end()) {
    send_error(app, message, "org.freedesktop.DBus.Error.InvalidArgs", "unknown property");
    return false;
  }
  append_variant(&reply, found->signature, [&](DBusMessageIter &variant) { found->append(&variant); });
  return true;
}

std::vector<Prop> menu_interface_properties() {
  return {{"Version", "u", [](DBusMessageIter *it) {
             dbus_uint32_t version = 3;
             dbus_message_iter_append_basic(it, DBUS_TYPE_UINT32, &version);
           }},
          {"TextDirection", "s", [](DBusMessageIter *it) { append_str(it, "ltr"); }},
          {"Status", "s", [](DBusMessageIter *it) { append_str(it, "normal"); }},
          {"IconThemePath", "as", [](DBusMessageIter *it) {
             DBusMessageIter array;
             dbus_message_iter_open_container(it, DBUS_TYPE_ARRAY, "s", &array);
             dbus_message_iter_close_container(it, &array);
           }}};
}

void handle_sni_method(AppState &app, DBusMessage *message) {
  const char *member = dbus_message_get_member(message);
  DBusMessage *reply = dbus_message_new_method_return(message);
  if (!reply) return;
  DBusMessageIter args;
  dbus_message_iter_init_append(reply, &args);
  if (std::strcmp(member, "Get") == 0) {
    DBusMessageIter in;
    dbus_message_iter_init(message, &in);
    if (!handle_properties(app, message, &in, sni_properties(app), args)) {
      dbus_message_unref(reply);
      return;
    }
  } else if (std::strcmp(member, "GetAll") == 0) {
    DBusMessageIter in;
    dbus_message_iter_init(message, &in);
    const char *interface = nullptr;
    next_arg(&in, &interface);
    DBusMessageIter dict;
    dbus_message_iter_open_container(&args, DBUS_TYPE_ARRAY, "{sv}", &dict);
    append_properties_dict(&dict, sni_properties(app));
    dbus_message_iter_close_container(&args, &dict);
  } else if (std::strcmp(member, "Activate") == 0) {
    const std::string target = "http://localhost:" + std::to_string(app.config.port);
    open_target(target);
  }
  dbus_connection_send(app.connection, reply, nullptr);
  dbus_message_unref(reply);
}

void dispatch_menu_event(AppState &app, dbus_int32_t id, const char *event) {
  if (std::strcmp(event, "clicked") != 0) return;
  if (id == MENU_ENABLED) {
    if (app.toggling) return;
    app.toggling = true;
    refresh_menu(app);
    const char *verb = app.core_on ? "disable" : "enable";
    const char *argv[] = {"systemctl", "--user", verb, "--now",
                          CORE_UNITS[0], CORE_UNITS[1], nullptr};
    pid_t pid = fork();
    if (pid == 0) {
      alarm(TOGGLE_TIMEOUT_SECONDS);
      execvp(argv[0], const_cast<char *const *>(argv));
      _exit(127);
    }
    app.toggle_pid = pid;
  } else if (id == MENU_OPEN_DECK) {
    open_target("http://localhost:" + std::to_string(app.config.port));
  } else if (id == MENU_OPEN_CONFIG) {
    open_target(app.config_dir + "/config.toml");
  } else if (id == MENU_EXIT) {
    g_quit = 1;
  }
}

void handle_menu_method(AppState &app, DBusMessage *message) {
  const char *member = dbus_message_get_member(message);
  DBusMessage *reply = dbus_message_new_method_return(message);
  if (!reply) return;
  DBusMessageIter args;
  dbus_message_iter_init_append(reply, &args);
  DBusMessageIter in;
  dbus_message_iter_init(message, &in);

  if (std::strcmp(member, "Get") == 0) {
    if (!handle_properties(app, message, &in, menu_interface_properties(), args)) {
      dbus_message_unref(reply);
      return;
    }
  } else if (std::strcmp(member, "GetAll") == 0) {
    const char *interface = nullptr;
    next_arg(&in, &interface);
    DBusMessageIter dict;
    dbus_message_iter_open_container(&args, DBUS_TYPE_ARRAY, "{sv}", &dict);
    append_properties_dict(&dict, menu_interface_properties());
    dbus_message_iter_close_container(&args, &dict);
  } else if (std::strcmp(member, "GetLayout") == 0) {
    dbus_int32_t parent = 0;
    dbus_int32_t depth = 0;
    if (!next_arg(&in, &parent) || !next_arg(&in, &depth)) {
      dbus_message_unref(reply);
      send_error(app, message, "org.freedesktop.DBus.Error.InvalidArgs", "bad GetLayout arguments");
      return;
    }
    dbus_message_iter_append_basic(&args, DBUS_TYPE_UINT32, &app.revision);
    append_menu_item(&args, parent, app, parent == 0 && depth != 0);
  } else if (std::strcmp(member, "GetGroupProperties") == 0) {
    std::vector<dbus_int32_t> ids;
    if (dbus_message_iter_get_arg_type(&in) == DBUS_TYPE_ARRAY) {
      DBusMessageIter array;
      dbus_message_iter_recurse(&in, &array);
      while (dbus_message_iter_get_arg_type(&array) == DBUS_TYPE_INT32) {
        dbus_int32_t id = 0;
        dbus_message_iter_get_basic(&array, &id);
        ids.push_back(id);
        dbus_message_iter_next(&array);
      }
    }
    if (ids.empty()) {
      ids.push_back(0);
      for (int item : MENU_ITEMS) ids.push_back(item);
    }
    DBusMessageIter result;
    dbus_message_iter_open_container(&args, DBUS_TYPE_ARRAY, "(ia{sv})", &result);
    for (dbus_int32_t id : ids) {
      DBusMessageIter structure;
      dbus_message_iter_open_container(&result, DBUS_TYPE_STRUCT, nullptr, &structure);
      dbus_message_iter_append_basic(&structure, DBUS_TYPE_INT32, &id);
      DBusMessageIter dict;
      dbus_message_iter_open_container(&structure, DBUS_TYPE_ARRAY, "{sv}", &dict);
      append_properties_dict(&dict, menu_properties(id, app));
      dbus_message_iter_close_container(&structure, &dict);
      dbus_message_iter_close_container(&result, &structure);
    }
    dbus_message_iter_close_container(&args, &result);
  } else if (std::strcmp(member, "GetProperty") == 0) {
    dbus_int32_t id = 0;
    const char *name = nullptr;
    if (!next_arg(&in, &id) || !next_arg(&in, &name)) {
      dbus_message_unref(reply);
      send_error(app, message, "org.freedesktop.DBus.Error.InvalidArgs", "bad GetProperty arguments");
      return;
    }
    auto props = menu_properties(id, app);
    auto found = std::find_if(props.begin(), props.end(), [&](const Prop &prop) {
      return std::strcmp(prop.name, name) == 0;
    });
    if (found == props.end()) {
      dbus_message_unref(reply);
      send_error(app, message, "org.freedesktop.DBus.Error.InvalidArgs", "unknown menu property");
      return;
    }
    append_variant(&args, found->signature, [&](DBusMessageIter &variant) { found->append(&variant); });
  } else if (std::strcmp(member, "Event") == 0) {
    dbus_int32_t id = 0;
    const char *event = nullptr;
    if (!next_arg(&in, &id) || !next_arg(&in, &event)) {
      dbus_message_unref(reply);
      send_error(app, message, "org.freedesktop.DBus.Error.InvalidArgs", "bad Event arguments");
      return;
    }
    dispatch_menu_event(app, id, event);
  } else if (std::strcmp(member, "EventGroup") == 0) {
    if (dbus_message_iter_get_arg_type(&in) == DBUS_TYPE_ARRAY) {
      DBusMessageIter array;
      dbus_message_iter_recurse(&in, &array);
      while (dbus_message_iter_get_arg_type(&array) == DBUS_TYPE_STRUCT) {
        DBusMessageIter structure;
        dbus_message_iter_recurse(&array, &structure);
        dbus_int32_t id = 0;
        const char *event = nullptr;
        if (dbus_message_iter_get_arg_type(&structure) == DBUS_TYPE_INT32) {
          dbus_message_iter_get_basic(&structure, &id);
          dbus_message_iter_next(&structure);
        }
        if (dbus_message_iter_get_arg_type(&structure) == DBUS_TYPE_STRING) {
          dbus_message_iter_get_basic(&structure, &event);
        }
        if (event) dispatch_menu_event(app, id, event);
        dbus_message_iter_next(&array);
      }
    }
  } else if (std::strcmp(member, "AboutToShow") == 0) {
    append_bool(&args, false);
  } else if (std::strcmp(member, "AboutToShowGroup") == 0) {
    DBusMessageIter first;
    dbus_message_iter_open_container(&args, DBUS_TYPE_ARRAY, "i", &first);
    dbus_message_iter_close_container(&args, &first);
    DBusMessageIter second;
    dbus_message_iter_open_container(&args, DBUS_TYPE_ARRAY, "i", &second);
    dbus_message_iter_close_container(&args, &second);
  }
  dbus_connection_send(app.connection, reply, nullptr);
  dbus_message_unref(reply);
}

DBusHandlerResult handle_message(DBusConnection *, DBusMessage *message, void *data) {
  auto *state = static_cast<AppState *>(data);
  const char *iface = dbus_message_get_interface(message);
  if (dbus_message_get_type(message) == DBUS_MESSAGE_TYPE_METHOD_CALL) {
    if (iface && std::strcmp(iface, PROPERTIES_NAME) == 0) {
      if (std::strcmp(dbus_message_get_path(message), SNI_PATH) == 0) handle_sni_method(*state, message);
      else if (std::strcmp(dbus_message_get_path(message), MENU_PATH) == 0) handle_menu_method(*state, message);
    } else if (iface && std::strcmp(iface, SNI_NAME) == 0) {
      handle_sni_method(*state, message);
    } else if (iface && std::strcmp(iface, MENU_NAME) == 0) {
      handle_menu_method(*state, message);
    }
  }
  return DBUS_HANDLER_RESULT_NOT_YET_HANDLED;
}

DBusHandlerResult handle_filter(DBusConnection *, DBusMessage *message, void *data) {
  auto *app = static_cast<AppState *>(data);
  if (dbus_message_is_signal(message, DBUS_NAME, "NameOwnerChanged")) {
    DBusMessageIter args;
    dbus_message_iter_init(message, &args);
    const char *name = nullptr;
    const char *old_owner = nullptr;
    const char *new_owner = nullptr;
    if (dbus_message_iter_get_arg_type(&args) == DBUS_TYPE_STRING) {
      dbus_message_iter_get_basic(&args, &name);
      dbus_message_iter_next(&args);
    }
    if (dbus_message_iter_get_arg_type(&args) == DBUS_TYPE_STRING) {
      dbus_message_iter_get_basic(&args, &old_owner);
      dbus_message_iter_next(&args);
    }
    if (dbus_message_iter_get_arg_type(&args) == DBUS_TYPE_STRING) {
      dbus_message_iter_get_basic(&args, &new_owner);
    }
    if (name && std::strcmp(name, WATCHER_NAME) == 0 && new_owner && *new_owner) {
      app->register_pending = true;
    }
  }
  return DBUS_HANDLER_RESULT_NOT_YET_HANDLED;
}

void register_with_watcher(AppState &app) {
  DBusMessage *message = dbus_message_new_method_call(WATCHER_NAME, WATCHER_PATH,
                                                      WATCHER_NAME, "RegisterStatusNotifierItem");
  if (!message) return;
  const char *service = app.service_name.c_str();
  DBusMessageIter args;
  dbus_message_iter_init_append(message, &args);
  dbus_message_iter_append_basic(&args, DBUS_TYPE_STRING, &service);
  DBusError error;
  dbus_error_init(&error);
  DBusMessage *reply = dbus_connection_send_with_reply_and_block(app.connection, message, 2000, &error);
  if (reply) {
    dbus_message_unref(reply);
    LOG_INFO("registered %s with %s", service, WATCHER_NAME);
    app.register_retry_at = 0;
  } else {
    if (app.register_retry_at == 0) {
      LOG_INFO("status notifier watcher not available yet; retrying in %ds", REGISTRATION_RETRY_MS / 1000);
    }
    app.register_retry_at = now_ms() + REGISTRATION_RETRY_MS;
  }
  dbus_message_unref(message);
  if (dbus_error_is_set(&error)) dbus_error_free(&error);
}

void poll_config(AppState &app) {
  uint64_t stamp = config_stamp(app.config_dir);
  if (stamp == app.config_mtime) return;
  app.config_mtime = stamp;
  TrayConfig updated;
  if (!load_tray_config(app.config_dir, updated)) {
    LOG_ERROR("config: cannot read port and tray.enabled; keeping last good values");
    return;
  }
  bool was_enabled = app.config.enabled;
  int old_port = app.config.port;
  app.config = updated;
  if (was_enabled != app.config.enabled) {
    const char *state = app.config.enabled ? "Active" : "Passive";
    send_signal(app, SNI_PATH, SNI_NAME, "NewStatus", "s", [&](DBusMessageIter &args) {
      dbus_message_iter_append_basic(&args, DBUS_TYPE_STRING, &state);
    });
    if (app.config.enabled && !app.toggling) app.core_on = core_units_on();
    if (!app.config.enabled) LOG_INFO("tray is hidden because [tray] enabled is false");
  }
  if (old_port != app.config.port) {
    send_signal(app, SNI_PATH, SNI_NAME, "NewToolTip", nullptr, [](DBusMessageIter &) {});
  }
  refresh_menu(app);
}

void poll_state(AppState &app) {
  if (!app.config.enabled || app.toggling) return;
  bool current = core_units_on();
  if (current != app.core_on) {
    app.core_on = current;
    refresh_menu(app);
  }
}

}  // namespace

int main(int argc, char **argv) {
  signal(SIGINT, on_signal);
  signal(SIGTERM, on_signal);
  std::string config_dir = config_dir_from_args(argc, argv);
  if (config_dir.empty()) config_dir = "/tmp";

  AppState app;
  app.config_dir = config_dir;
  if (!load_tray_config(config_dir, app.config)) {
    LOG_ERROR("config: cannot read %s/config.toml", config_dir.c_str());
    return 2;
  }
  app.config_mtime = config_stamp(config_dir);
  app.core_on = app.config.enabled ? core_units_on() : false;
  app.next_config_poll = now_ms() + CONFIG_POLL_MS;
  app.next_state_poll = now_ms() + STATE_POLL_MS;

  DBusError error;
  dbus_error_init(&error);
  app.connection = dbus_bus_get_private(DBUS_BUS_SESSION, &error);
  if (!app.connection) {
    LOG_ERROR("cannot connect to the D-Bus session bus: %s", error.message ? error.message : "unknown error");
    dbus_error_free(&error);
    return 2;
  }
  dbus_error_free(&error);
  dbus_connection_set_exit_on_disconnect(app.connection, FALSE);

  app.service_name = "org.kde.StatusNotifierItem-" + std::to_string(getpid()) + "-1";
  dbus_error_init(&error);
  int reply = dbus_bus_request_name(app.connection, app.service_name.c_str(),
                                    DBUS_NAME_FLAG_DO_NOT_QUEUE, &error);
  if (dbus_error_is_set(&error) || reply != DBUS_REQUEST_NAME_REPLY_PRIMARY_OWNER) {
    LOG_ERROR("cannot own %s", app.service_name.c_str());
    if (dbus_error_is_set(&error)) dbus_error_free(&error);
    dbus_connection_close(app.connection);
    dbus_connection_unref(app.connection);
    return 2;
  }

  DBusObjectPathVTable sni_vtable{};
  sni_vtable.message_function = handle_message;
  DBusObjectPathVTable menu_vtable{};
  menu_vtable.message_function = handle_message;
  if (!dbus_connection_register_object_path(app.connection, SNI_PATH, &sni_vtable, &app) ||
      !dbus_connection_register_object_path(app.connection, MENU_PATH, &menu_vtable, &app)) {
    LOG_ERROR("cannot register tray D-Bus objects");
    dbus_connection_close(app.connection);
    dbus_connection_unref(app.connection);
    return 1;
  }
  dbus_connection_add_filter(app.connection, handle_filter, &app, nullptr);
  dbus_error_init(&error);
  dbus_bus_add_match(app.connection,
                     "type='signal',sender='org.freedesktop.DBus',interface='org.freedesktop.DBus',"
                     "member='NameOwnerChanged',arg0='org.kde.StatusNotifierWatcher'",
                     &error);
  if (dbus_error_is_set(&error)) dbus_error_free(&error);

  register_with_watcher(app);
  LOG_INFO("pokadot tray running (enabled=%s)", app.config.enabled ? "true" : "false");

  while (!g_quit) {
    long now = now_ms();
    if (now >= app.next_config_poll) {
      poll_config(app);
      app.next_config_poll = now + CONFIG_POLL_MS;
    }
    if (now >= app.next_state_poll) {
      poll_state(app);
      app.next_state_poll = now + STATE_POLL_MS;
    }
    if (app.register_pending || (app.register_retry_at && now >= app.register_retry_at)) {
      app.register_pending = false;
      register_with_watcher(app);
    }
    if (app.toggle_pid > 0) {
      int status = 0;
      pid_t result = waitpid(app.toggle_pid, &status, WNOHANG);
      if (result == app.toggle_pid || (result < 0 && errno != EINTR)) {
        app.toggle_pid = -1;
        app.toggling = false;
        app.core_on = core_units_on();
        refresh_menu(app);
      }
    }
    dbus_connection_read_write_dispatch(app.connection, DISPATCH_TIMEOUT_MS);
  }

  LOG_INFO("pokadot tray exiting");
  dbus_connection_close(app.connection);
  dbus_connection_unref(app.connection);
  return 0;
}
