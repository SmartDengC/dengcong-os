import {api} from "./api.js";
import {byId} from "./ui.js";

const MAX_MIMO_LENGTH = 1200;
const FIRST_CHUNK_TARGET = 300;
const SINGLE_CHUNK_LIMIT = 450;
const NEXT_CHUNK_TARGET = 750;
const MAX_CACHE_ENTRIES = 24;
const SPEED_OPTIONS = [1, 1.25, 1.5, 2];
const SPEED_STORAGE_KEY = "dengcong-tts-rate";

const PLAY_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path class="rap-fill" d="M7 5.5v13l11-6.5z"/></svg>';
const PAUSE_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect class="rap-fill" x="6" y="5" width="4" height="14" rx="1"/><rect class="rap-fill" x="14" y="5" width="4" height="14" rx="1"/></svg>';
const SPEAKER_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M11 5L6 9H2v6h4l5 4V5z"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>';
const STOP_SQUARE_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><rect class="rap-fill" x="6" y="6" width="12" height="12" rx="2"/></svg>';

function codePointLen(text) {
  return Array.from(text).length;
}

function splitLongUnit(unit, limit) {
  const chars = Array.from(unit);
  if (chars.length <= limit) return [unit];
  const parts = [];
  let cursor = 0;
  while (cursor < chars.length) {
    let end = Math.min(cursor + limit, chars.length);
    if (end < chars.length) {
      let splitAt = -1;
      const floor = cursor + Math.floor(limit * 0.55);
      for (let i = end - 1; i >= floor; i--) {
        if (/[，,、；;：:\s]/u.test(chars[i])) {
          splitAt = i + 1;
          break;
        }
      }
      if (splitAt > cursor) end = splitAt;
    }
    const piece = chars.slice(cursor, end).join("").trim();
    if (piece) parts.push(piece);
    cursor = end;
  }
  return parts;
}

export function splitSpeechChunks(rawText) {
  const text = String(rawText || "").trim();
  if (!text) return [];
  if (codePointLen(text) <= SINGLE_CHUNK_LIMIT) return [text];

  const roughUnits = text
    .split(/\n{2,}|(?<=[。！？；!?])|\n+/u)
    .map(part => part.trim())
    .filter(Boolean);

  const chunks = [];
  let current = "";
  let currentLimit = FIRST_CHUNK_TARGET;

  const pushCurrent = () => {
    if (!current) return;
    chunks.push(current);
    current = "";
    currentLimit = NEXT_CHUNK_TARGET;
  };

  for (const unit of roughUnits) {
    const pieces = splitLongUnit(unit, Math.min(MAX_MIMO_LENGTH, currentLimit));
    for (const piece of pieces) {
      if (!current) {
        current = piece;
        continue;
      }
      const sep = "\n";
      if (codePointLen(current) + sep.length + codePointLen(piece) <= currentLimit) {
        current += sep + piece;
      } else {
        pushCurrent();
        // Re-check if piece fits the new limit
        if (codePointLen(piece) <= Math.min(MAX_MIMO_LENGTH, currentLimit)) {
          current = piece;
        } else {
          const subPieces = splitLongUnit(piece, Math.min(MAX_MIMO_LENGTH, currentLimit));
          for (const sub of subPieces) {
            if (!current) current = sub;
            else if (codePointLen(current) + 1 + codePointLen(sub) <= currentLimit) current += "\n" + sub;
            else {
              pushCurrent();
              current = sub;
            }
          }
        }
      }
    }
  }
  pushCurrent();
  return chunks.length ? chunks : splitLongUnit(text, MAX_MIMO_LENGTH);
}

function formatClock(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return "0:00";
  const total = Math.floor(seconds);
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  return `${mins}:${String(secs).padStart(2, "0")}`;
}

function loadSavedRate() {
  try {
    const raw = Number(window.localStorage.getItem(SPEED_STORAGE_KEY));
    if (SPEED_OPTIONS.includes(raw)) return raw;
  } catch (_) { /* ignore storage errors */ }
  return 1;
}

function saveRate(rate) {
  try {
    window.localStorage.setItem(SPEED_STORAGE_KEY, String(rate));
  } catch (_) { /* ignore storage errors */ }
}

function isEditableNode(node) {
  const el = node?.nodeType === 1 ? node : node?.parentElement;
  if (!el) return false;
  return Boolean(el.closest("input, textarea, select, [contenteditable='true'], [contenteditable='']"));
}

function formatSpeed(rate) {
  return `${Number.isInteger(rate) ? rate : rate}x`;
}

export function createSpeakButton(text, label, sourceKey, {onClick, className = "", showText = false, buttonText = "朗读"} = {}) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = `dc-speak-btn${showText ? " dc-speak-pill" : ""}${className ? " " + className : ""}`;
  button.dataset.speakKey = sourceKey;
  button.dataset.speakLabel = label || "朗读";
  button.dataset.speakState = "idle";
  if (showText) button.dataset.speakText = buttonText;
  button.title = `朗读${label || ""}（MiMo TTS）`;
  button.setAttribute("aria-label", `朗读${label || ""}`);
  button.innerHTML = showText ? `${SPEAKER_ICON}<span>${buttonText}</span>` : SPEAKER_ICON;
  button.addEventListener("pointerdown", event => event.stopPropagation());
  button.addEventListener("click", event => {
    event.preventDefault();
    event.stopPropagation();
    const content = typeof text === "function" ? text() : text;
    if (typeof onClick === "function") onClick(content, label, sourceKey);
  });
  return button;
}

export function createReadAloud() {
  const workspace = byId("workspace");
  const popover = byId("read-aloud-popover");
  const selectionBtn = byId("read-aloud-selection-btn");
  const player = byId("read-aloud-player");
  const playPauseBtn = byId("read-aloud-play-pause");
  const labelEl = byId("read-aloud-label");
  const chunkEl = byId("read-aloud-chunk");
  const statusEl = byId("read-aloud-status");
  const trackRow = byId("read-aloud-track-row");
  const progressEl = byId("read-aloud-progress");
  const timeEl = byId("read-aloud-time");
  const speedBtn = byId("read-aloud-speed");
  const stopBtn = byId("read-aloud-stop");

  const cache = new Map();
  let selectedText = "";
  let playbackRate = loadSavedRate();
  let activeSession = null;
  let playerState = {sourceKey: "", label: "", status: "idle", error: ""};
  let isSeeking = false;
  let isPointerDown = false;
  let pointerAnchor = null;
  let pointerUpRaf = 0;
  let repositionRaf = 0;

  function emitState() {
    const detail = {
      sourceKey: playerState.sourceKey,
      label: playerState.label,
      status: playerState.status,
      error: playerState.error,
    };
    document.querySelectorAll(".dc-speak-btn[data-speak-key]").forEach(btn => {
      const isCurrent = Boolean(detail.sourceKey) && btn.dataset.speakKey === detail.sourceKey &&
        ["loading", "playing", "paused", "needs_play"].includes(detail.status);
      btn.dataset.speakState = isCurrent ? detail.status : "idle";
      btn.classList.toggle("is-active", isCurrent);
      btn.classList.toggle("is-loading", isCurrent && detail.status === "loading");
      btn.setAttribute("aria-pressed", isCurrent ? "true" : "false");
      const label = btn.dataset.speakLabel || "";
      btn.title = isCurrent ? `停止朗读${label}` : `朗读${label}（MiMo TTS）`;
      btn.setAttribute("aria-label", isCurrent ? `停止朗读${label}` : `朗读${label}`);
      const icon = isCurrent ? STOP_SQUARE_ICON : SPEAKER_ICON;
      if (btn.dataset.speakText) {
        btn.innerHTML = icon;
        const textNode = document.createElement("span");
        textNode.textContent = isCurrent ? "停止" : btn.dataset.speakText;
        btn.append(textNode);
      } else {
        btn.innerHTML = icon;
      }
    });
    document.dispatchEvent(new CustomEvent("dengcong:read-aloud-state", {detail}));
  }

  function cacheGet(text) {
    if (!cache.has(text)) return null;
    const entry = cache.get(text);
    cache.delete(text);
    cache.set(text, entry);
    return entry;
  }

  function cacheSet(text, url) {
    if (cache.has(text)) {
      const prev = cache.get(text);
      if (prev.url !== url && prev.url !== activeSession?.activeUrl) {
        URL.revokeObjectURL(prev.url);
      }
      cache.delete(text);
    }
    cache.set(text, {url});
    while (cache.size > MAX_CACHE_ENTRIES) {
      let evictedKey = null;
      for (const [key, value] of cache.entries()) {
        if (value.url !== activeSession?.activeUrl) {
          evictedKey = key;
          break;
        }
      }
      if (evictedKey === null) break;
      const entry = cache.get(evictedKey);
      cache.delete(evictedKey);
      URL.revokeObjectURL(entry.url);
    }
  }

  function clearCache() {
    for (const entry of cache.values()) {
      URL.revokeObjectURL(entry.url);
    }
    cache.clear();
  }

  function hidePopover() {
    popover.hidden = true;
    pointerAnchor = null;
  }

  function getSelectionEndRect(selection) {
    if (!selection || selection.isCollapsed || !selection.rangeCount) return null;
    try {
      if (selection.focusNode) {
        const focusRange = document.createRange();
        focusRange.setStart(selection.focusNode, selection.focusOffset);
        focusRange.collapse(true);
        const focusRects = Array.from(focusRange.getClientRects()).filter(r => r.height > 0 || r.width > 0);
        if (focusRects.length) return focusRects[focusRects.length - 1];
      }
    } catch (_) { /* fall back to range rects */ }
    const range = selection.getRangeAt(0);
    const rects = Array.from(range.getClientRects()).filter(r => r.width > 0 || r.height > 0);
    return rects[rects.length - 1] || range.getBoundingClientRect() || null;
  }

  function placePopoverAt(anchorX, anchorY, fallbackBottom) {
    if (anchorY < 0 || anchorY > window.innerHeight || anchorX < 0 || anchorX > window.innerWidth) {
      popover.hidden = true;
      return;
    }
    popover.hidden = false;
    const popRect = popover.getBoundingClientRect();
    const gapX = 8;
    const gapY = 12;
    const width = popRect.width || 60;
    const height = popRect.height || 26;
    let left = anchorX + gapX;
    if (left + width > window.innerWidth - 8) {
      left = anchorX - width - gapX;
    }
    let top = anchorY - height - gapY;
    if (top < 8) {
      top = Math.min(window.innerHeight - height - 8, (fallbackBottom ?? anchorY) + 12);
    }
    left = Math.min(window.innerWidth - width - 8, Math.max(8, left));
    top = Math.min(window.innerHeight - height - 8, Math.max(8, top));
    popover.style.top = `${Math.round(top)}px`;
    popover.style.left = `${Math.round(left)}px`;
  }

  function positionPopover(selection, pointer = null) {
    const endRect = getSelectionEndRect(selection);
    if (!endRect || (endRect.width === 0 && endRect.height === 0)) {
      hidePopover();
      return;
    }
    if (pointer) {
      pointerAnchor = {
        dx: pointer.x - endRect.right,
        dy: pointer.y - endRect.top,
      };
      placePopoverAt(pointer.x, pointer.y, Math.max(pointer.y, endRect.bottom));
      return;
    }
    if (pointerAnchor) {
      const anchorX = endRect.right + pointerAnchor.dx;
      const anchorY = endRect.top + pointerAnchor.dy;
      placePopoverAt(anchorX, anchorY, endRect.bottom);
      return;
    }
    placePopoverAt(endRect.right, endRect.top, endRect.bottom);
  }

  function updateSelection({pointer = null, suppressShow = false} = {}) {
    const selection = window.getSelection();
    const page = workspace.querySelector("[data-page]:not([hidden])");
    const editable = isEditableNode(selection?.anchorNode) ||
      isEditableNode(selection?.focusNode) ||
      isEditableNode(document.activeElement);
    const inPage = !workspace.hidden && page && selection && !selection.isCollapsed && !editable &&
      page.contains(selection.anchorNode) && page.contains(selection.focusNode);
    const next = inPage ? selection.toString().trim() : "";
    selectedText = next;
    if (!next) {
      hidePopover();
      return;
    }
    if (suppressShow || isPointerDown) {
      popover.hidden = true;
      return;
    }
    positionPopover(selection, pointer);
  }

  function scheduleReposition() {
    if (popover.hidden || repositionRaf) return;
    repositionRaf = window.requestAnimationFrame(() => {
      repositionRaf = 0;
      if (!selectedText || isPointerDown) return hidePopover();
      const selection = window.getSelection();
      if (!selection || selection.isCollapsed) return hidePopover();
      positionPopover(selection);
    });
  }

  function updateTrackUI() {
    const audio = activeSession?.audio;
    const duration = audio && Number.isFinite(audio.duration) ? audio.duration : 0;
    const current = audio && Number.isFinite(audio.currentTime) ? audio.currentTime : 0;
    if (!isSeeking) {
      progressEl.value = duration > 0 ? String(Math.min(100, (current / duration) * 100)) : "0";
    }
    timeEl.textContent = duration > 0 ? `${formatClock(current)} / ${formatClock(duration)}` : "";
    timeEl.hidden = !(duration > 0);
    progressEl.disabled = !(duration > 0);
  }

  function renderPlayer() {
    const status = playerState.status;
    if (status === "idle") {
      player.hidden = true;
      player.dataset.state = "idle";
      emitState();
      return;
    }
    player.hidden = false;
    player.dataset.state = status;
    labelEl.textContent = playerState.label || "朗读";

    const total = activeSession?.chunks?.length || 0;
    const idx = activeSession?.index ?? 0;
    if (total > 1 && status !== "error") {
      chunkEl.hidden = false;
      chunkEl.textContent = `${Math.min(idx + 1, total)}/${total}`;
    } else {
      chunkEl.hidden = true;
      chunkEl.textContent = "";
    }

    if (status === "loading") {
      statusEl.textContent = "正在生成音频…";
      statusEl.dataset.state = "loading";
      trackRow.hidden = true;
      playPauseBtn.innerHTML = PLAY_ICON;
      playPauseBtn.disabled = true;
      playPauseBtn.setAttribute("aria-label", "生成中");
    } else if (status === "playing") {
      statusEl.textContent = "正在朗读";
      statusEl.dataset.state = "playing";
      trackRow.hidden = false;
      playPauseBtn.innerHTML = PAUSE_ICON;
      playPauseBtn.disabled = false;
      playPauseBtn.setAttribute("aria-label", "暂停朗读");
      playPauseBtn.title = "暂停";
    } else if (status === "paused") {
      statusEl.textContent = "已暂停";
      statusEl.dataset.state = "paused";
      trackRow.hidden = false;
      playPauseBtn.innerHTML = PLAY_ICON;
      playPauseBtn.disabled = false;
      playPauseBtn.setAttribute("aria-label", "继续朗读");
      playPauseBtn.title = "继续";
    } else if (status === "needs_play") {
      statusEl.textContent = "音频已生成，请点击播放";
      statusEl.dataset.state = "needs_play";
      trackRow.hidden = false;
      playPauseBtn.innerHTML = PLAY_ICON;
      playPauseBtn.disabled = false;
      playPauseBtn.setAttribute("aria-label", "播放音频");
      playPauseBtn.title = "播放音频";
    } else if (status === "error") {
      statusEl.textContent = playerState.error || "MiMo TTS 朗读未能完成。";
      statusEl.dataset.state = "error";
      trackRow.hidden = true;
      playPauseBtn.innerHTML = PLAY_ICON;
      playPauseBtn.disabled = false;
      playPauseBtn.setAttribute("aria-label", "重试朗读");
      playPauseBtn.title = "重试";
    }

    speedBtn.textContent = formatSpeed(playbackRate);
    speedBtn.setAttribute("aria-label", `播放倍速 ${formatSpeed(playbackRate)}`);
    updateTrackUI();
    emitState();
  }

  function cleanupSessionAudio(session) {
    if (!session) return;
    if (session.audio) {
      session.audio.onended = null;
      session.audio.onerror = null;
      session.audio.ontimeupdate = null;
      session.audio.onloadedmetadata = null;
      session.audio.pause();
      session.audio = null;
    }
    session.activeUrl = "";
  }

  function stop() {
    if (activeSession) {
      const session = activeSession;
      activeSession = null;
      session.controller.abort();
      cleanupSessionAudio(session);
    }
    isSeeking = false;
    playerState = {sourceKey: "", label: "", status: "idle", error: ""};
    renderPlayer();
  }

  function reset({clearCache: shouldClearCache = false} = {}) {
    selectedText = "";
    hidePopover();
    stop();
    if (shouldClearCache) clearCache();
  }

  function fetchChunk(session, text) {
    const cached = cacheGet(text);
    if (cached) return Promise.resolve(cached.url);
    if (session.inFlight) {
      return session.inFlight.text === text
        ? session.inFlight.promise
        : session.inFlight.promise.catch(() => null).then(() => {
            if (activeSession !== session || session.controller.signal.aborted) {
              throw new DOMException("Aborted", "AbortError");
            }
            return fetchChunk(session, text);
          });
    }
    const promise = api("/speech/mimo", {text, authorize_mimo: true},
      session.controller.signal, {audio: true})
      .then(blob => {
        if (session.controller.signal.aborted) {
          throw new DOMException("Aborted", "AbortError");
        }
        const url = URL.createObjectURL(blob);
        cacheSet(text, url);
        return url;
      })
      .finally(() => {
        if (session.inFlight?.promise === promise) {
          session.inFlight = null;
        }
      });
    session.inFlight = {text, promise};
    return promise;
  }

  function maybePrefetchNext(session) {
    const nextIndex = session.index + 1;
    if (activeSession !== session || nextIndex >= session.chunks.length) return;
    const nextText = session.chunks[nextIndex];
    if (cache.has(nextText) || session.inFlight) return;
    fetchChunk(session, nextText).catch(() => {
      // Prefetch errors are retried transparently when playback advances.
    });
  }

  async function startAudioUrl(session, url) {
    if (activeSession !== session) return;
    cleanupSessionAudio(session);
    session.activeUrl = url;
    const audio = new Audio(url);
    audio.playbackRate = playbackRate;
    audio.ontimeupdate = () => {
      if (activeSession === session) updateTrackUI();
    };
    audio.onloadedmetadata = () => {
      if (activeSession === session) updateTrackUI();
    };
    audio.onended = () => {
      if (activeSession !== session) return;
      if (session.index + 1 < session.chunks.length) {
        session.index += 1;
        playCurrentChunk(session);
      } else {
        stop();
      }
    };
    audio.onerror = () => {
      if (activeSession !== session) return;
      playerState = {...playerState, status: "error", error: "无法播放 MiMo 音频，请重试。"};
      renderPlayer();
    };
    session.audio = audio;
    playerState = {...playerState, status: "playing", error: ""};
    renderPlayer();
    try {
      await audio.play();
      if (activeSession !== session) return;
      maybePrefetchNext(session);
    } catch (error) {
      if (activeSession !== session) return;
      if (error.name === "NotAllowedError") {
        playerState = {...playerState, status: "needs_play", error: ""};
        renderPlayer();
      } else {
        playerState = {...playerState, status: "error", error: "无法播放 MiMo 音频，请重试。"};
        renderPlayer();
      }
    }
  }

  async function playCurrentChunk(session) {
    if (activeSession !== session) return;
    const chunkText = session.chunks[session.index];
    const cached = cacheGet(chunkText);
    if (cached) {
      await startAudioUrl(session, cached.url);
      return;
    }
    cleanupSessionAudio(session);
    playerState = {...playerState, status: "loading", error: ""};
    renderPlayer();
    try {
      const url = await fetchChunk(session, chunkText);
      if (activeSession !== session) return;
      await startAudioUrl(session, url);
    } catch (error) {
      if (activeSession !== session || error.name === "AbortError") return;
      playerState = {
        ...playerState,
        status: "error",
        error: error.message || "MiMo TTS 朗读未能完成。",
      };
      renderPlayer();
    }
  }

  function speakText(text, label = "选中文字", sourceKey = "") {
    const cleaned = String(text || "").trim();
    if (!cleaned || workspace.hidden) return;
    stop();
    hidePopover();
    const chunks = splitSpeechChunks(cleaned);
    if (!chunks.length) return;
    const session = {
      text: cleaned,
      label: label || "选中文字",
      sourceKey: sourceKey || `text:${cleaned.slice(0, 24)}`,
      chunks,
      index: 0,
      controller: new AbortController(),
      inFlight: null,
      audio: null,
      activeUrl: "",
    };
    activeSession = session;
    playerState = {
      sourceKey: session.sourceKey,
      label: session.label,
      status: "loading",
      error: "",
    };
    renderPlayer();
    playCurrentChunk(session);
  }

  function toggleText(text, label = "朗读", sourceKey = "") {
    const isSameActive = Boolean(sourceKey) &&
      activeSession?.sourceKey === sourceKey &&
      ["loading", "playing", "paused", "needs_play"].includes(playerState.status);
    if (isSameActive) {
      stop();
      return;
    }
    speakText(text, label, sourceKey);
  }

  async function handlePlayPause() {
    const session = activeSession;
    if (!session) return;
    if (playerState.status === "error") {
      playCurrentChunk(session);
      return;
    }
    if (!session.audio) return;
    if (playerState.status === "playing") {
      session.audio.pause();
      playerState = {...playerState, status: "paused", error: ""};
      renderPlayer();
      return;
    }
    playerState = {...playerState, status: "playing", error: ""};
    renderPlayer();
    try {
      await session.audio.play();
      if (activeSession !== session) return;
      maybePrefetchNext(session);
    } catch (error) {
      if (activeSession !== session) return;
      if (error.name === "NotAllowedError") {
        playerState = {...playerState, status: "needs_play", error: ""};
      } else {
        playerState = {...playerState, status: "error", error: "无法播放 MiMo 音频，请重试。"};
      }
      renderPlayer();
    }
  }

  function cycleSpeed() {
    const idx = SPEED_OPTIONS.indexOf(playbackRate);
    playbackRate = SPEED_OPTIONS[(idx + 1) % SPEED_OPTIONS.length];
    saveRate(playbackRate);
    if (activeSession?.audio) {
      activeSession.audio.playbackRate = playbackRate;
    }
    renderPlayer();
  }

  document.addEventListener("pointerdown", event => {
    if (popover.contains(event.target)) return;
    if (pointerUpRaf) {
      window.cancelAnimationFrame(pointerUpRaf);
      pointerUpRaf = 0;
    }
    isPointerDown = true;
    hidePopover();
  }, {capture: true, passive: true});
  document.addEventListener("pointerup", event => {
    if (popover.contains(event.target)) return;
    isPointerDown = false;
    const pointer = {x: event.clientX, y: event.clientY};
    if (pointerUpRaf) window.cancelAnimationFrame(pointerUpRaf);
    pointerUpRaf = window.requestAnimationFrame(() => {
      pointerUpRaf = 0;
      updateSelection({pointer});
    });
  }, {capture: true, passive: true});
  document.addEventListener("pointercancel", () => {
    isPointerDown = false;
  }, {capture: true, passive: true});
  document.addEventListener("selectionchange", () => {
    if (isPointerDown || pointerUpRaf) {
      updateSelection({suppressShow: true});
      return;
    }
    pointerAnchor = null;
    updateSelection();
  });
  document.addEventListener("scroll", scheduleReposition, {capture: true, passive: true});
  window.addEventListener("resize", scheduleReposition, {passive: true});

  selectionBtn.addEventListener("pointerdown", event => event.preventDefault());
  selectionBtn.addEventListener("click", () => {
    if (!selectedText) return;
    speakText(selectedText, "选中文字", "selection");
  });

  playPauseBtn.addEventListener("click", handlePlayPause);
  speedBtn.addEventListener("click", cycleSpeed);
  stopBtn.addEventListener("click", stop);

  progressEl.addEventListener("pointerdown", () => { isSeeking = true; });
  progressEl.addEventListener("pointerup", () => { isSeeking = false; });
  progressEl.addEventListener("input", () => {
    const audio = activeSession?.audio;
    if (!audio || !Number.isFinite(audio.duration) || audio.duration <= 0) return;
    const ratio = Math.max(0, Math.min(1, Number(progressEl.value) / 100));
    audio.currentTime = ratio * audio.duration;
    timeEl.textContent = `${formatClock(audio.currentTime)} / ${formatClock(audio.duration)}`;
  });
  progressEl.addEventListener("change", () => { isSeeking = false; });

  document.addEventListener("dengcong:speak", event => {
    const detail = event.detail || {};
    if (!detail.text) return;
    if (detail.toggle) toggleText(detail.text, detail.label, detail.sourceKey);
    else speakText(detail.text, detail.label, detail.sourceKey);
  });

  document.addEventListener("keydown", event => {
    if (event.key !== "Escape") return;
    if (!popover.hidden) hidePopover();
    if (playerState.status !== "idle") stop();
  });

  window.addEventListener("pagehide", () => reset({clearCache: true}));

  const controller = {
    speak: speakText,
    toggle: toggleText,
    stop,
    reset,
    getState: () => ({...playerState}),
  };
  window.dengcongReadAloud = controller;
  return controller;
}
