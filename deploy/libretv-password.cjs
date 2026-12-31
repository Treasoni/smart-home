const fs = require("node:fs");
const { randomBytes } = require("node:crypto");

const directory = "/run/libretv-auth";
const filename = "password.json";
const credential = `${directory}/${filename}`;
const fallback = process.env.PASSWORD;
// Keep native auth active with an undisclosed credential until setup.
const locked = randomBytes(32).toString("hex");

function password() {
  let fd;
  try {
    fd = fs.openSync(credential, fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW | fs.constants.O_NONBLOCK);
  } catch (error) {
    if (error.code === "ENOENT" && fs.lstatSync(directory).isDirectory()) {
      return fallback || locked;
    }
    throw error;
  }
  try {
    const info = fs.fstatSync(fd);
    if (!info.isFile() || info.size > 4096) return locked;
    const { password: saved } = JSON.parse(fs.readFileSync(fd, "utf8"));
    if (typeof saved !== "string" || !saved.trim() || /\p{Cc}/u.test(saved)) return locked;
    const length = [...saved].length;
    return length >= 12 && length <= 128 ? saved : locked;
  } finally {
    fs.closeSync(fd);
  }
}

function refreshPassword() {
  try {
    process.env.PASSWORD = password();
  } catch {
    process.env.PASSWORD = locked;
  }
}

refreshPassword();
try {
  // The writer replaces the file atomically, so watch the directory.
  const watcher = fs.watch(directory, { persistent: false }, (_event, name) => {
    if (name === filename || name === null) refreshPassword();
  });
  watcher.on("error", () => watcher.close());
} catch {
  // Polling also covers a file system without notifications.
}
setInterval(refreshPassword, 1000).unref();
