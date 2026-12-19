import {byId} from "./ui.js";

const MAX_SELECTION_LENGTH = 6000;

export function createReadAloud() {
  const workspace = byId("workspace");
  const panel = byId("read-aloud");
  const button = byId("read-aloud-toggle");
  const notice = byId("read-aloud-status");
  const synth = window.speechSynthesis;
  let selected = "";
  let activeUtterance = null;

  function refresh() {
    panel.hidden = !selected && !activeUtterance;
    button.textContent = activeUtterance ? "停止朗读" : "朗读选中文字";
  }

  function updateSelection() {
    const selection = window.getSelection();
    const page = workspace.querySelector("[data-page]:not([hidden])");
    const inPage = !workspace.hidden && page && selection && !selection.isCollapsed &&
      page.contains(selection.anchorNode) && page.contains(selection.focusNode);
    const next = inPage ? selection.toString().trim() : "";
    if (next === selected) return;
    selected = next;
    if (!activeUtterance) notice.textContent = "";
    refresh();
  }

  function stop() {
    if (activeUtterance) {
      activeUtterance = null;
      synth.cancel();
    }
    notice.textContent = "";
    refresh();
  }

  function reset() {
    selected = "";
    stop();
  }

  function play() {
    if (activeUtterance) return stop();
    if (!selected || workspace.hidden) return;
    if (!synth || typeof window.SpeechSynthesisUtterance !== "function") {
      notice.textContent = "此浏览器不支持朗读。";
      return;
    }
    if (selected.length > MAX_SELECTION_LENGTH) {
      notice.textContent = "选中的文字过长，请分段朗读。";
      return;
    }
    const language = /\p{Script=Han}/u.test(selected) ? /^(zh|cmn)(-|$)/i : /^en(-|$)/i;
    const voices = synth.getVoices().filter(voice => voice.localService && language.test(voice.lang));
    const voice = voices.find(voice => voice.default) || voices[0];
    if (!voice) {
      notice.textContent = "没有找到匹配的本地语音，请在设备设置中添加语音后重试。";
      return;
    }

    const chunks = selected.split(/(?<=[。！？；!?])|(?<=\.)\s+|\n+/u)
      .flatMap(sentence => sentence.match(/.{1,140}(?:\s|$)|.{1,140}/gu) || [])
      .map(text => text.trim()).filter(Boolean);
    function speak(index) {
      if (index === chunks.length) {
        activeUtterance = null;
        notice.textContent = "";
        refresh();
        return;
      }
      const utterance = new SpeechSynthesisUtterance(chunks[index]);
      utterance.voice = voice;
      utterance.lang = voice.lang;
      utterance.onend = () => { if (activeUtterance === utterance) speak(index + 1); };
      utterance.onerror = () => {
        if (activeUtterance !== utterance) return;
        activeUtterance = null;
        notice.textContent = "朗读未能完成，请重试。";
        refresh();
      };
      activeUtterance = utterance;
      notice.textContent = "正在朗读";
      refresh();
      try { synth.speak(utterance); }
      catch (_) { utterance.onerror(); }
    }
    speak(0);
  }

  document.addEventListener("selectionchange", updateSelection);
  // Clicking the control must leave the text selection in place.
  button.addEventListener("pointerdown", event => event.preventDefault());
  button.addEventListener("click", play);
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && activeUtterance) stop();
  });
  window.addEventListener("pagehide", reset);
  synth?.getVoices();
  return {reset};
}
