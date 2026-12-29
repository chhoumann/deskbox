// @ts-check

/** @template {Element} T @param {string} selector @param {ParentNode} [root] @returns {T} */
export const $ = (selector, root = document) => /** @type {T} */ (root.querySelector(selector))
/** @param {string} selector @param {ParentNode} [root] @returns {HTMLElement[]} */
export const $$ = (selector, root = document) => [...root.querySelectorAll(selector)].map((element) => /** @type {HTMLElement} */ (element))

/** Lets one button of a group be pressed. @param {HTMLElement[]} buttons @param {(button: HTMLElement) => void} chosen */
export function group(buttons, chosen) {
  for (const button of buttons) {
    button.addEventListener("click", () => {
      for (const other of buttons) other.setAttribute("aria-pressed", String(other === button))
      chosen(button)
    })
  }
}
