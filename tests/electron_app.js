// electron electron_app.js: a window with fields.html
const { app, BrowserWindow } = require('electron')
app.whenReady().then(() => new BrowserWindow({ width: 600, height: 760 }).loadFile('fields.html'))
