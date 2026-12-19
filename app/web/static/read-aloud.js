import {api} from "./api.js";
import {byId} from "./ui.js";

const MAX_SELECTION_LENGTH = 6000;
const MAX_MIMO_LENGTH = 1200;

export function createReadAloud() {
  const workspace = byId("workspace");
  const panel = byId("read-aloud");
  const button = byId("read-aloud-toggle");
  const mimoButton = byId("mimo-read-aloud");
  const notice = byId("read-aloud-status");
  const synth = window.speechSynthesis;
  let selected = "";
  let activeUtterance = null;
  let mimo = null;

  function refresh() {
    panel.hidden = !selected && !activeUtterance && !mimo;
    button.textContent = activeUtterance ? "停止朗读" : "本地朗读";
    button.disabled = Boolean(mimo);
    mimoButton.disabled = Boolean(activeUtterance);
    mimoButton.textContent = mimo?.needsPlay ? "播放 MiMo 音频"
      : mimo ? "停止 MiMo 朗读" : "MiMo 朗读";
  }

  function updateSelection() {
    const selection = window.getSelection();
    const page = workspace.querySelector("[data-page]:not([hidden])");
    const inPage = !workspace.hidden && page && selection && !selection.isCollapsed &&
      page.contains(selection.anchorNode) && page.contains(selection.focusNode);
    const next = inPage ? selection.toString().trim() : "";
    if (next === selected) return;
    selected = next;
    if (!activeUtterance && !mimo) notice.textContent = "";
    refresh();
  }

  function stop() {
    if (activeUtterance) {
      activeUtterance = null;
      synth.cancel();
    }
    if (mimo) {
      const playback = mimo;
      mimo = null;
      playback.controller.abort();
      playback.audio?.pause();
      if (playback.url) URL.revokeObjectURL(playback.url);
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

  async function playMimoAudio(playback) {
    playback.needsPlay = false;
    notice.textContent = "正在朗读";
    refresh();
    try {
      await playback.audio.play();
    } catch (error) {
      if (mimo !== playback) return;
      if (error.name === "NotAllowedError") {
        playback.needsPlay = true;
        notice.textContent = "音频已生成，请点击播放。";
        refresh();
      } else {
        stop();
        notice.textContent = "无法播放 MiMo 音频，请重试。";
      }
    }
  }

  async function playMimo() {
    if (mimo?.needsPlay) return playMimoAudio(mimo);
    if (mimo) return stop();
    if (!selected || workspace.hidden || activeUtterance) return;
    if (Array.from(selected).length > MAX_MIMO_LENGTH) {
      notice.textContent = "MiMo 每次最多朗读 1200 字，请缩短选区。";
      return;
    }
    const playback = {controller: new AbortController()};
    mimo = playback;
    notice.textContent = "MiMo 正在生成音频…";
    refresh();
    try {
      const audio = await api("/speech/mimo", {text: selected, authorize_mimo: true},
        playback.controller.signal, {audio: true});
      if (mimo !== playback) return;
      playback.url = URL.createObjectURL(audio);
      playback.audio = new Audio(playback.url);
      playback.audio.onended = () => { if (mimo === playback) stop(); };
      playback.audio.onerror = () => {
        if (mimo !== playback) return;
        stop();
        notice.textContent = "无法播放 MiMo 音频，请重试。";
      };
      await playMimoAudio(playback);
    } catch (error) {
      if (mimo !== playback) return;
      stop();
      notice.textContent = error.message || "MiMo 朗读未能完成。";
    }
  }

  document.addEventListener("selectionchange", updateSelection);
  // Clicking the control must leave the text selection in place.
  button.addEventListener("pointerdown", event => event.preventDefault());
  mimoButton.addEventListener("pointerdown", event => event.preventDefault());
  button.addEventListener("click", play);
  mimoButton.addEventListener("click", playMimo);
  document.addEventListener("keydown", event => {
    if (event.key === "Escape" && (activeUtterance || mimo)) stop();
  });
  window.addEventListener("pagehide", reset);
  synth?.getVoices();
  return {reset};
}
