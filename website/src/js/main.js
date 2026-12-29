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
/** @type {HTMLElement} */
const timeline = $(".timeline", film)
/** @type {HTMLCanvasElement} */
const canvas = $("canvas", timeline)
/** @type {HTMLInputElement} */
const slider = $("input", timeline) // its value is the number of a call, so the arrow keys go from call to call
const clock = $(".clock", film)
const callName = $(".call b", film)
const callText = $(".call span", film)
let second = 0 // of the run
let shownAt = -Infinity
let wanted = !matchMedia("(prefers-reduced-motion: reduce)").matches

/** @param {number} seconds */
const minutes = (seconds) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`

/** Where a call is on the track, as its left edge and width in CSS pixels. @param {typeof calls[number]} call @param {number} width */
const mark = ([at, took], width) => [(at / RUN_SECONDS) * width, Math.max(1.5, (took / RUN_SECONDS) * width - 1)]

function drawTimeline() {
  const { width, height } = canvas.getBoundingClientRect()
  const scale = devicePixelRatio
  canvas.width = Math.round(width * scale)
  canvas.height = Math.round(height * scale)
  const context = /** @type {CanvasRenderingContext2D} */ (canvas.getContext("2d"))
  context.scale(scale, scale)
  const style = getComputedStyle(canvas)
  const [ink, look, pointer] = [style.color, getComputedStyle(callText).color, style.getPropertyValue("--pointer")]
  for (const call of calls) {
    const [left, wide] = mark(call, width)
    const input = call[2] !== "see"
    context.fillStyle = input ? pointer : look
    context.globalAlpha = call[0] <= second ? 1 : 0.32
    const [top, tall] = input ? [0.3, 0.4] : [0.4, 0.2]
    context.fillRect(left, height * top, wide, height * tall)
  }
  context.globalAlpha = 1
  context.fillStyle = ink
  context.fillRect(Math.min((second / RUN_SECONDS) * width, width - 2), 0, 2, height)
}

/** The call under a point of the track, or else the nearest one. Later marks lie on top. @param {number} clientX */
function callAt(clientX) {
  const { left, width } = canvas.getBoundingClientRect()
  const x = Math.floor(clientX) + 0.5 - left // the middle of the pixel
  const distances = calls.map((call) => {
    const [start, wide] = mark(call, width)
    return Math.max(0, start - x, x - start - wide)
  })
  return distances.lastIndexOf(Math.min(...distances))
}

/** @param {number} time @param {number} [picked] the call to show, whatever the time */
function show(time, picked) {
  second = time
  const index = picked ?? Math.max(0, calls.findLastIndex(([start]) => start <= time))
  const [, , tool, text] = calls[index]
  slider.value = String(index)
  slider.setAttribute("aria-valuetext", `${minutes(time)}, ${tool}`)
  clock.textContent = minutes(time)
  drawTimeline()
  const now = performance.now()
  if (picked === undefined && now - shownAt < 700) return // calls pass faster than anyone reads
  shownAt = now
  callName.textContent = tool
  callText.textContent = text
}

let frame = 0
function follow() {
  cancelAnimationFrame(frame)
  if (video.paused) return
  show(Math.min(video.currentTime * SPEED, RUN_SECONDS))
  frame = requestAnimationFrame(follow)
}

// Cloudflare serves static files without byte ranges. Safari then plays no video and Chrome cannot seek, so the film is
// fetched whole and played from memory.
/** @type {Promise<void> | undefined} */
let loading
const load = () => (loading ??= fetchFilm())
async function fetchFilm() {
  try {
    const response = await fetch("media/run.mp4")
    if (!response.ok) throw new Error(`The film could not be loaded: ${response.status}`)
    video.src = URL.createObjectURL(await response.blob())
  } catch (error) {
    loading = undefined // the next click tries again
    throw error
  }
}

async function play() {
  await load()
  if (wanted) await video.play()
}
/** Autoplay can be blocked, and the film can fail to load. The poster and the play button stay. */
const tryToPlay = () => play().catch(() => {})

/** Stops the film at a call, since at this speed the next one follows at once. @param {number} index */
async function pick(index) {
  wanted = false
  video.pause()
  const [at] = calls[index]
  show(at, index)
  await load().catch(() => {})
  if (second === at) video.currentTime = at / SPEED // nothing else was picked meanwhile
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
  if (wanted) tryToPlay()
  else video.pause()
})
slider.addEventListener("input", () => pick(Number(slider.value)))
// A finger that starts on the track may be scrolling the page. It scrubs only once it has clearly moved sideways.
const SIDEWAYS = 8 // pixels, more than a finger wobbles in a tap
let press = { x: 0, y: 0, scrubs: false }
timeline.addEventListener("pointerdown", (event) => {
  press = { x: event.clientX, y: event.clientY, scrubs: event.pointerType !== "touch" }
  timeline.setPointerCapture(event.pointerId)
})
timeline.addEventListener("pointermove", (event) => {
  if (!(event.buttons & 1)) return
  const [across, down] = [Math.abs(event.clientX - press.x), Math.abs(event.clientY - press.y)]
  press.scrubs ||= across > SIDEWAYS && across > down
  if (press.scrubs) pick(callAt(event.clientX))
})
timeline.addEventListener("click", (event) => {
  pick(callAt(event.pointerType === "touch" ? press.x : event.clientX)) // the click of a tap is rounded, up to a mark too far
  slider.focus({ preventScroll: true }) // for the arrow keys. Earlier, the press itself would take the focus away again
})
new ResizeObserver(drawTimeline).observe(canvas)

const POSTER_SECOND = 2096 // the moment that the poster shows
show(wanted ? 0 : POSTER_SECOND)
new IntersectionObserver(([entry]) => {
  if (!entry.isIntersecting) video.pause()
  else if (wanted) tryToPlay()
}).observe(video)

// ---------------------------------------------------------------- the benchmark

const MEASURES = {
  cost: { most: 20, unit: "API list price", scale: "$0 to $20", text: (/** @type {string} */ value) => `$${value}` },
  time: { most: 160, unit: "Minutes", scale: "0 to 160", text: (/** @type {string} */ value) => value },
  looks: { most: 420, unit: "Calls of see", scale: "0 to 420", text: (/** @type {string} */ value) => value },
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
  const { most, unit, scale, text } = MEASURES[measure]
  $(".unit").textContent = unit
  $("thead .plot").textContent = scale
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
