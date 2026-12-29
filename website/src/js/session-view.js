// @ts-check
import { $, $$, group } from "./dom.js"
import { steps } from "./session.js"

const WIDTH = 1280
const HEIGHT = 800

// What the desktop shows after each step, and the point that the next step clicks.
/** @type {{ image: string, alt: string, next?: [number, number] }[]} */
const SCREENS = [
  { image: "media/step-1.webp", alt: "A paint program with an empty canvas fills the desktop", next: [23, 777] },
  { image: "media/step-2.webp", alt: "A palette of 45 colours has opened above the colour button", next: [49, 612] },
  { image: "media/step-3.webp", alt: "The palette is closed and the colour button is blue" },
  { image: "media/step-4.webp", alt: "A blue flower with ten petals, drawn on the canvas in one stroke" },
  { image: "media/step-5.webp", alt: "The native GTK save dialog covers most of the desktop", next: [1140, 772] },
  { image: "media/step-6.webp", alt: "The dialog is closed and the title of the window is rose.png" },
]

/** @param {string} tag @param {string} className @param {string} [text] */
function element(tag, className, text = "") {
  const made = document.createElement(tag)
  made.className = className
  made.textContent = text
  return made
}

/** @param {string} name @param {Record<string, string | number>} attributes */
function shape(name, attributes) {
  const made = document.createElementNS("http://www.w3.org/2000/svg", name)
  for (const [key, value] of Object.entries(attributes)) made.setAttribute(key, String(value))
  return made
}

export function startSession() {
  const section = $("#session")
  /** @type {HTMLElement} */
  const desktop = $(".desktop", section)
  /** @type {HTMLImageElement} */
  const image = $("img", desktop)
  const overlay = $(".overlay", desktop)
  /** @type {HTMLButtonElement} */
  const target = $(".target", desktop)
  /** @type {HTMLElement} */
  const readout = $(".readout", desktop)
  const log = $(".log", section)
  const sent = $(".sent", section)
  const tabs = $$(".steps button", section)
  const [previous, next] = [".prev", ".next"].map((name) => /** @type {HTMLButtonElement} */ ($(name, section)))
  let current = 0
  /** @type {"shell" | "mcp"} */
  let mode = "shell"

  /** @param {HTMLElement} box @param {number} x @param {number} y */
  const place = (box, x, y) => {
    box.style.left = `${(x / WIDTH) * 100}%`
    box.style.top = `${(y / HEIGHT) * 100}%`
  }

  function draw() {
    const commands = steps[current][mode]
    const screen = SCREENS[current] // none after the last step, which removes the desktop
    const parts = commands.flatMap((command) => command.parts ?? [])
    const rows = commands.flatMap((command) => command.rows ?? [])
    tabs.forEach((tab, index) => (index === current ? tab.setAttribute("aria-current", "step") : tab.removeAttribute("aria-current")))
    previous.disabled = current === 0
    next.disabled = current === steps.length - 1
    desktop.classList.toggle("off", !screen)
    if (screen) {
      image.src = screen.image
      image.alt = screen.alt
    }

    overlay.replaceChildren()
    if (parts.length) {
      const holes = parts.map(([x, y, w, h]) => `M${x} ${y}h${w}v${h}h${-w}z`).join("")
      overlay.append(shape("path", { class: "veil", d: `M0 0h${WIDTH}v${HEIGHT}H0z${holes}` }))
      for (const [x, y, width, height] of parts) overlay.append(shape("rect", { class: "part", x, y, width, height }))
    }

    target.hidden = !screen?.next
    if (screen?.next) {
      const [x, y] = screen.next
      place(target, x, y)
      target.dataset.at = `${x} ${y}`
      target.classList.toggle("flip", x > WIDTH / 2)
      target.setAttribute("aria-label", `Click at ${x} ${y}`)
    }

    log.replaceChildren()
    for (const command of commands) {
      const line = element("p", "cmd")
      for (const part of command.line.split(/(\d+,? \d+)/)) line.append(/^\d+,? \d+$/.test(part) ? element("i", "", part) : part)
      log.append(line)
      if (command.code) log.append(element("pre", "code", command.code))
      if (command.out) log.append(element("p", "out", command.out))
      if (command.rows) log.append(controls(command.rows, screen?.next))
      if (command.more) log.append(element("p", "out", command.more))
    }
    log.scrollTop = 0
    sent.textContent = describe(rows.length, parts)
  }

  /** The controls that see listed. Each is a square on the desktop, which grows under the mouse. @param {[string, number, number][]} rows @param {[number, number]} [aim] */
  function controls(rows, aim) {
    const small = Math.max(8, (4 * WIDTH) / desktop.clientWidth) // at least 4px on a phone
    const list = element("ul", "rows")
    for (const [name, x, y] of rows) {
      const dot = shape("rect", { class: "dot" })
      /** @param {boolean} on */
      const point = (on) => {
        const size = on ? 24 : small
        for (const [key, value] of Object.entries({ x: x - size / 2, y: y - size / 2, width: size, height: size })) dot.setAttribute(key, String(value))
        dot.classList.toggle("on", on)
        if (on || mode === "shell") overlay.append(dot)
        else dot.remove()
      }
      point(false)
      const row = element("li", x === aim?.[0] && y === aim[1] ? "on" : "")
      row.append(element("span", "", name), element("span", "at", `@ ${x} ${y}`))
      row.addEventListener("pointerenter", () => point(true))
      row.addEventListener("pointerleave", () => point(false))
      list.append(row)
    }
    return list
  }

  /** @param {number} count @param {number[][]} parts */
  function describe(count, parts) {
    if (!SCREENS[current]) return "The desktop is gone, with everything in it."
    if (mode === "shell") return `${count} controls in view. Each square is one that see listed, at the x y to click.`
    if (!parts.length) return `MCP sent the whole screen, because ${current ? "most of it changed" : "this is the first look"}.`
    const share = parts.reduce((sum, [, , width, height]) => sum + width * height, 0) / (WIDTH * HEIGHT)
    return `MCP sent only what changed: ${parts.length === 1 ? "one picture" : `${parts.length} pictures`}, ${Math.round(share * 100)}% of the screen.`
  }

  /** @param {number} step */
  const go = (step) => {
    current = Math.max(0, Math.min(steps.length - 1, step))
    const held = document.activeElement
    draw()
    const tab = tabs[current]
    if (held?.matches("[hidden], :disabled")) tab.focus({ preventScroll: true }) // the button that was pressed is gone
    const list = /** @type {HTMLElement} */ (tab.closest("ol"))
    list.scrollTo({ left: tab.offsetLeft - list.clientWidth / 2 + tab.offsetWidth / 2, behavior: "smooth" })
  }
  tabs.forEach((tab, index) => tab.addEventListener("click", () => go(index)))
  previous.addEventListener("click", () => go(current - 1))
  next.addEventListener("click", () => go(current + 1))
  target.addEventListener("click", () => go(current + 1))
  target.addEventListener("pointerenter", () => {
    /** @type {HTMLElement | null} */
    const row = log.querySelector(".on")
    if (row) log.scrollTo({ top: row.offsetTop - log.clientHeight / 2, behavior: "smooth" })
  })
  group($$("[data-mode]", section), (button) => {
    mode = /** @type {"shell" | "mcp"} */ (button.dataset.mode)
    draw()
  })

  // Under the mouse, the desktop shows the x y that click would take.
  desktop.addEventListener("pointermove", (event) => {
    if (event.pointerType !== "mouse" || event.target === target || desktop.classList.contains("off")) return void (readout.hidden = true)
    const box = desktop.getBoundingClientRect()
    const [x, y] = [((event.clientX - box.left) / box.width) * WIDTH, ((event.clientY - box.top) / box.height) * HEIGHT].map(Math.floor)
    readout.hidden = false
    readout.textContent = `${x} ${y}`
    place(readout, x, y)
    readout.style.translate = `${x > WIDTH - 140 ? "calc(-100% - 10px)" : "14px"} ${y > HEIGHT - 60 ? "calc(-100% - 10px)" : "14px"}`
  })
  desktop.addEventListener("pointerleave", () => (readout.hidden = true))

  draw()
  new IntersectionObserver(([entry], observer) => {
    if (!entry.isIntersecting) return
    observer.disconnect()
    for (const { image } of SCREENS) new Image().src = image
  }, { rootMargin: "400px" }).observe(section)
}
