// @ts-check
import { $, $$, group } from "./dom.js"
import { calls } from "./run.js"
import { startSession } from "./session-view.js"

// ---------------------------------------------------------------- theme

const root = document.documentElement
const systemDark = matchMedia("(prefers-color-scheme: dark)")
const isDark = () => (root.dataset.theme ? root.dataset.theme === "dark" : systemDark.matches)
$(".theme").addEventListener("click", () => {
  const theme = isDark() ? "light" : "dark"
  root.dataset.theme = theme
  try {
    localStorage.theme = theme
  } catch {} // storage is blocked: the choice lasts for this page
  drawTimeline()
})
systemDark.addEventListener("change", () => drawTimeline())

// ---------------------------------------------------------------- tabs and copy

for (const list of $$('[role="tablist"]')) {
  const tabs = $$('[role="tab"]', list)
  /** @param {HTMLElement} tab */
  const select = (tab) => {
    for (const other of tabs) {
      const chosen = other === tab
      other.setAttribute("aria-selected", String(chosen))
      other.tabIndex = chosen ? 0 : -1
      $(`#${other.getAttribute("aria-controls")}`).toggleAttribute("hidden", !chosen)
    }
  }
  list.addEventListener("click", (event) => {
    const tab = /** @type {Element} */ (event.target).closest('[role="tab"]')
    if (tab) select(/** @type {HTMLElement} */ (tab))
  })
  list.addEventListener("keydown", (event) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[event.key]
    if (!step) return
    const next = tabs[(tabs.indexOf(/** @type {HTMLElement} */ (document.activeElement)) + step + tabs.length) % tabs.length]
    select(next)
    next.focus()
  })
}

for (const button of $$(".copy")) {
  const icon = $("use", button)
  button.addEventListener("click", async () => {
    const code = $("pre:not([hidden])", /** @type {Element} */ (button.closest(".snippet")))
    try {
      await navigator.clipboard.writeText(code.textContent ?? "")
    } catch {
      // Embedded browsers refuse the clipboard. What is selected can still be copied, if need be by hand.
      getSelection()?.selectAllChildren(code)
      if (!document.execCommand("copy")) return
    }
    icon.setAttribute("href", "#i-check")
    button.setAttribute("aria-label", "Copied")
    setTimeout(() => {
      icon.setAttribute("href", "#i-copy")
      button.setAttribute("aria-label", "Copy")
    }, 1600)
  })
}

// ---------------------------------------------------------------- the time-lapse and its track of calls

const SPEED = 80
const RUN_SECONDS = 2242
/** @type {HTMLElement} */
const film = $(".film")
/** @type {HTMLVideoElement} */
const video = $("video", film)
/** @type {HTMLCanvasElement} */
const canvas = $("canvas", film)
/** @type {HTMLInputElement} */
const slider = $("input", film)
const clock = $(".clock", film)
const callName = $(".call b", film)
const callText = $(".call span", film)
let shownAt = -Infinity
let wanted = !matchMedia("(prefers-reduced-motion: reduce)").matches

/** @param {number} seconds */
const minutes = (seconds) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`

function drawTimeline() {
  const { width, height } = canvas.getBoundingClientRect()
  const scale = devicePixelRatio
  canvas.width = Math.round(width * scale)
  canvas.height = Math.round(height * scale)
  const context = /** @type {CanvasRenderingContext2D} */ (canvas.getContext("2d"))
  const style = getComputedStyle(canvas)
  const [ink, look] = [style.color, getComputedStyle(callText).color]
  const now = Number(slider.value)
  /** @param {number} second */
  const x = (second) => (second / RUN_SECONDS) * canvas.width
  for (const [at, took, tool] of calls) {
    const input = tool !== "see"
    context.fillStyle = input ? "#ff6600" : look
    context.globalAlpha = at <= now ? 1 : 0.32
    const [top, tall] = input ? [0.3, 0.4] : [0.4, 0.2]
    context.fillRect(x(at), canvas.height * top, Math.max(1.5 * scale, x(took) - scale), canvas.height * tall)
  }
  context.globalAlpha = 1
  context.fillStyle = ink
  context.fillRect(Math.min(x(now), canvas.width - 2 * scale), 0, 2 * scale, canvas.height)
}

/** @param {number} second @param {boolean} [at_once] */
function show(second, at_once = false) {
  slider.value = String(second)
  slider.setAttribute("aria-valuetext", minutes(second))
  clock.textContent = minutes(second)
  drawTimeline()
  const now = performance.now()
  if (!at_once && now - shownAt < 700) return // calls pass faster than anyone reads
  shownAt = now
  const call = calls.findLast(([start]) => start <= second) ?? calls[0]
  callName.textContent = call[2]
  callText.textContent = call[3]
}

function follow() {
  show(Math.min(video.currentTime * SPEED, RUN_SECONDS))
  if (!video.paused) requestAnimationFrame(follow)
}

// Cloudflare serves static files without byte ranges. Safari then plays no video and Chrome cannot seek, so the film is
// fetched whole and played from memory.
/** @type {Promise<void> | undefined} */
let loading
const load = () =>
  (loading ??= (async () => {
    const response = await fetch("media/run.mp4")
    video.src = URL.createObjectURL(await response.blob())
  })())
/** @param {number} second */
async function play(second = video.currentTime) {
  await load()
  video.currentTime = second
  if (wanted) await video.play().catch(() => {}) // autoplay is blocked: the play button stays
}

video.addEventListener("play", () => {
  film.classList.add("playing")
  $(".play", film).setAttribute("aria-label", "Pause")
  follow()
})
video.addEventListener("pause", () => {
  film.classList.remove("playing")
  $(".play", film).setAttribute("aria-label", "Play")
})
$(".play", film).addEventListener("click", () => {
  wanted = video.paused
  if (wanted) play()
  else video.pause()
})
slider.addEventListener("input", () => {
  const second = Number(slider.value)
  show(second, true)
  play(second / SPEED)
})
new ResizeObserver(drawTimeline).observe(canvas)

if (wanted) show(0, true)
else show(RUN_SECONDS, true) // the poster is the end of the run
new IntersectionObserver(([entry]) => {
  if (!entry.isIntersecting) video.pause()
  else if (wanted) play()
}).observe(video)

// ---------------------------------------------------------------- the benchmark

const MEASURES = {
  cost: { most: 20, unit: "$0 to $20 at list price", text: (/** @type {string} */ value) => `$${value}` },
  time: { most: 160, unit: "0 to 160 minutes", text: (/** @type {string} */ value) => value },
  looks: { most: 420, unit: "0 to 420 calls of see", text: (/** @type {string} */ value) => value },
}
const runs = $$("tbody tr").map((row) => {
  const pair = document.createElement("span")
  pair.className = "pair"
  const [line, was, now] = ["", "was", "now"].map((name) => {
    const part = document.createElement("i")
    part.className = name
    pair.append(part)
    return part
  })
  $(".plot", row).append(pair)
  return { row, line, was, now }
})

/** @param {keyof typeof MEASURES} measure */
function chart(measure) {
  const { most, unit, text } = MEASURES[measure]
  $("thead .unit").textContent = unit
  for (const { row, line, was, now } of runs) {
    const [before, after] = (row.dataset[measure] ?? "").split(" ")
    $(".old", row).textContent = text(before)
    $(".new", row).textContent = text(after)
    const [a, b] = [Number(before) / most, Number(after) / most]
    was.style.left = `${a * 100}%`
    now.style.left = `${b * 100}%`
    line.style.left = `${Math.min(a, b) * 100}%`
    line.style.width = `${Math.abs(a - b) * 100}%`
  }
}

group($$("[data-measure]"), (button) => chart(/** @type {keyof typeof MEASURES} */ (button.dataset.measure)))
chart("cost")

startSession()
