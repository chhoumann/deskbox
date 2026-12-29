// Checks the built site: links, tokens, contents and the numbers of the benchmark.
import assert from "node:assert/strict"
import { existsSync, readFileSync, readdirSync, statSync } from "node:fs"
import path from "node:path"

const DIST = path.join(import.meta.dirname, "dist")
const files = readdirSync(DIST, { recursive: true, encoding: "utf8" }).filter((file) => statSync(path.join(DIST, file)).isFile())
const texts = files.filter((file) => /\.(html|css|js|svg|txt)$|_headers$/.test(file)).map((file) => ({ file, text: readFileSync(path.join(DIST, file), "utf8") }))
/** @param {string} pattern */
const text = (pattern) => texts.filter(({ file }) => file.match(pattern)).map((entry) => entry.text).join("\n")

// Every host that the site may name. Anything else, such as a private address, fails.
const HOSTS = ["bagerbach.com", "deskbox.bagerbach.com", "github.com", "lucide.dev", "www.w3.org", "scripts.sil.org", "openfontlicense.org"]
for (const { file, text } of texts) {
  for (const [url, host] of text.matchAll(/https?:\/\/([^/\s"'<>)]+)/g)) assert(HOSTS.includes(host), `${file} names ${url}`)
  assert(!/[\u2013\u2014]/.test(text), `${file} has a long dash`)
  assert(!/\/home\/(?!agent\b)|\/Users\//.test(text), `${file} has a path of a home directory`)
}

// Whatever a page or stylesheet loads exists.
const css = text("css$")
const js = text("js$")
for (const { file, text } of texts.filter(({ file }) => /\.(html|css|js)$/.test(file))) {
  const found = [...text.matchAll(/(?:src|href|poster)="([^"#:]+)"|url\("([^"]+)"\)|"(media\/[^"]+)"/g)].map((match) => match[1] ?? match[2] ?? match[3])
  for (const link of found) assert(link === "/" || existsSync(path.join(DIST, link)), `${file} loads ${link}, which does not exist`)
}

for (const { file, text } of texts.filter(({ file }) => file.endsWith(".html"))) {
  const ids = [...text.matchAll(/\bid="([^"]+)"/g)].map(([, id]) => id)
  assert.equal(new Set(ids).size, ids.length, `${file} uses an id twice`)
  for (const [, id] of text.matchAll(/(?:href="#|aria-controls="|aria-labelledby=")([^"]+)"/g)) assert(ids.includes(id), `${file} points to #${id}, which does not exist`)
  for (const [tag] of text.matchAll(/<img[^>]*>/g)) assert(/\balt="/.test(tag) && /\bwidth="/.test(tag) && /\bheight="/.test(tag), `${file}: no alt or size in ${tag}`)
  assert(!/\sstyle="/.test(text), `${file} has a style attribute, which the content security policy blocks`)
}

// Tokens: each is defined once and used, and nothing else is used.
const root = css.slice(css.indexOf(":root {"), css.indexOf("}", css.indexOf(":root {")))
const defined = [...root.matchAll(/(--[\w-]+):/g)].map(([, name]) => name)
const used = new Set([...css.matchAll(/var\((--[\w-]+)/g)].map(([, name]) => name))
assert.equal(new Set(defined).size, defined.length, "a token is defined twice")
assert.deepEqual([...used].filter((name) => !defined.includes(name)), [], "tokens without a definition")
assert.deepEqual(defined.filter((name) => !used.has(name)), [], "tokens that nothing uses")

// Classes in the stylesheet that no page has.
const pages = text("html$") + js
const classes = new Set([...css.replaceAll(/url\([^)]*\)|format\([^)]*\)/g, "").matchAll(/\.([a-z][\w-]*)/g)].map(([, name]) => name))
assert.deepEqual([...classes].filter((name) => !new RegExp(`["\\s]${name}["\\s]`).test(pages)), [], "classes that nothing uses")

// The rows add up to the totals in the text. The totals add up unrounded costs, hence the cent.
const index = text("^index.html$")
const rows = [...index.matchAll(/data-cost="(\S+) (\S+)" data-time="\S+ \S+" data-looks="(\S+) (\S+)".*?class="old">\$(\S+?)<.*?class="new">\$(\S+?)<.*?class="grade">(\w+) \/ (\w+)</g)].map((match) => match.slice(1))
assert.equal(rows.length, 12)
/** @param {number} column */
const sum = (column) => rows.reduce((total, row) => total + Number(row[column]), 0)
/** @param {number} actual @param {number} stated */
const near = (actual, stated) => assert(Math.abs(actual - stated) < 0.015, `the rows add up to ${actual}, the text says ${stated}`)
near(sum(0), 122.97)
near(sum(1), 64.07)
assert.deepEqual([sum(2), sum(3)], [2963, 847])
for (const row of rows) assert.deepEqual([row[4], row[5]], [row[0], row[1]])
const both = rows.filter((row) => row[6] === "Pass" && row[7] === "Pass").map((row) => Number(row[1]) / Number(row[0]))
assert.equal(both.length, 9)
assert.deepEqual([Math.min(...both), Math.max(...both), Math.exp(both.reduce((total, ratio) => total + Math.log(ratio), 0) / 9)].map((ratio) => ratio.toFixed(2)), ["0.37", "0.69", "0.51"])
for (const stated of ["$122.97", "$64.07", "48%", "2,963", "847", "0.37x", "0.69x", "0.51x"]) assert(index.includes(stated), `the text no longer says ${stated}`)

console.log(`${files.length} files, ${Math.round(files.reduce((total, file) => total + statSync(path.join(DIST, file)).size, 0) / 1024)} KB: all checks passed`)
