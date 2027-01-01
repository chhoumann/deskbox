// electron electron_app.js [PAGE]: a window with fields.html or another page
const { app, BrowserWindow } = require('electron')
app.whenReady().then(() => new BrowserWindow({ width: 600, height: 760 }).loadFile(process.argv[2] ?? 'fields.html'))
