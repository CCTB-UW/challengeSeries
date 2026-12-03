import css from "./board.css?inline";

const style = document.createElement("style");
style.textContent = css;
document.head.appendChild(style);

function shake(el) {
  el.classList.remove("challenge-series-shake");
  void el.offsetWidth; // restart animation
  el.classList.add("challenge-series-shake");
}

function isLocked(button) {
  return !!(button && button.querySelector(".challenge-series-badge.locked"));
}

document.addEventListener(
  "click",
  event => {
    // locked series challenges on the board: don't open them
    const button = event.target.closest(".challenge-button");
    if (button && isLocked(button)) {
      event.preventDefault();
      event.stopImmediatePropagation();
      shake(button);
    }
  },
  true,
);
