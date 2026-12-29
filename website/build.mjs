// Builds src/ into dist/. Everything a page loads gets a name with a hash of its content, so that browsers may keep it.
import { createHash } from "node:crypto"
import { cpSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from "node:fs"
import path from "node:path"

const SRC = path.join(import.meta.dirname, "src")
const DIST = path.join(import.meta.dirname, "dist")
/** @type {[string, string][]} */
const renamed = []

/** @param {string} text */
const linked = (text) => renamed.reduce((result, [from, to]) => result.replaceAll(from, to), text)
/** @param {string | Buffer} content @param {string} encoding */
const sha256 = (content, encoding) => createHash("sha256").update(content).digest(/** @type {"hex" | "base64"} */ (encoding))

/** @param {string} name @param {string | Buffer} content */
function publish(name, content) {
  const { dir, name: base, ext } = path.parse(name)
  const file = path.join(dir, `${base}.${sha256(content, "hex").slice(0, 10)}${ext}`)
  mkdirSync(path.join(DIST, dir), { recursive: true })
  writeFileSync(path.join(DIST, file), content)
  renamed.push([name, file])
}

/** @param {string} name */
const read = (name) => readFileSync(path.join(SRC, name), "utf8")

rmSync(DIST, { recursive: true, force: true })
mkdirSync(path.join(DIST, "fonts"), { recursive: true })
for (const folder of ["fonts", "media"]) {
  for (const file of readdirSync(path.join(SRC, folder))) {
    if (file.endsWith("LICENSE.txt")) cpSync(path.join(SRC, folder, file), path.join(DIST, folder, file))
    else publish(`${folder}/${file}`, readFileSync(path.join(SRC, folder, file)))
  }
}
publish("site.css", linked(readdirSync(path.join(SRC, "css")).sort().map((file) => read(`css/${file}`)).join("\n")))
// Each module after the ones it imports.
for (const file of ["dom.js", "run.js", "session.js", "session-view.js", "main.js"]) {
  publish(`js/${file}`, linked(read(`js/${file}`)))
  renamed.push([`"./${file}"`, `"./${path.basename(renamed[renamed.length - 1][1])}"`])
}

const html = ["index.html", "404.html"].map((name) => ({ name, text: linked(read(name)) }))
for (const { name, text } of html) writeFileSync(path.join(DIST, name), text)
for (const name of ["favicon.svg", "og.png", "robots.txt"]) cpSync(path.join(SRC, name), path.join(DIST, name))

const inline = new Set(html.flatMap(({ text }) => [...text.matchAll(/<script>(.*?)<\/script>/gs)].map(([, code]) => `'sha256-${sha256(code, "base64")}'`)))
const policy = `default-src 'none'; script-src 'self' ${[...inline].join(" ")}; style-src 'self'; img-src 'self'; media-src blob:; connect-src 'self'; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`
const forever = ["/fonts/*", "/media/*", "/js/*", "/site.*"].map((where) => `${where}\n  Cache-Control: public, max-age=31536000, immutable\n`)
writeFileSync(path.join(DIST, "_headers"), `/*
  Content-Security-Policy: ${policy}
  X-Content-Type-Options: nosniff
  Referrer-Policy: strict-origin-when-cross-origin
  Permissions-Policy: camera=(), geolocation=(), microphone=()

${forever.join("\n")}`)
