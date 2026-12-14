/* RQMS v2: voice announcements through the PC speaker (Web Speech API + a short chime).
   Used by the display screen, and by the staff dashboard when "Announce calls on this PC" is on. */
(function () {
  "use strict";

  let audioContext = null;
  let voice = null;
  const queue = [];
  let speaking = false;
  const ANNOUNCEMENT_REPETITIONS = 2;

  function pickVoice() {
    if (!("speechSynthesis" in window)) return;
    const voices = window.speechSynthesis.getVoices();
    voice =
      voices.find(function (v) { return v.lang === "en-PH"; }) ||
      voices.find(function (v) { return v.lang === "en-US" && /Zira|Aria|Jenny|Female/i.test(v.name); }) ||
      voices.find(function (v) { return /^en[-_]/i.test(v.lang); }) ||
      null;
  }

  if ("speechSynthesis" in window) {
    pickVoice();
    window.speechSynthesis.addEventListener("voiceschanged", pickVoice);
  }

  /* Browsers only allow sound after a click; call this from a click handler. */
  function unlock() {
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (AudioCtx && !audioContext) audioContext = new AudioCtx();
      if (audioContext && audioContext.state === "suspended") audioContext.resume();
      if ("speechSynthesis" in window) window.speechSynthesis.speak(new SpeechSynthesisUtterance(" "));
    } catch (error) {
      /* sound stays off; the screen still works */
    }
  }

  function chime() {
    if (!audioContext) return Promise.resolve();
    return new Promise(function (resolve) {
      const now = audioContext.currentTime;
      [880, 660].forEach(function (frequency, index) {
        const osc = audioContext.createOscillator();
        const gain = audioContext.createGain();
        osc.frequency.value = frequency;
        gain.gain.setValueAtTime(0.0001, now + index * 0.35);
        gain.gain.exponentialRampToValueAtTime(0.35, now + index * 0.35 + 0.03);
        gain.gain.exponentialRampToValueAtTime(0.0001, now + index * 0.35 + 0.32);
        osc.connect(gain).connect(audioContext.destination);
        osc.start(now + index * 0.35);
        osc.stop(now + index * 0.35 + 0.34);
      });
      setTimeout(resolve, 800);
    });
  }

  /* "R-1205-004" -> speaks the service prefix and every date/sequence digit. */
  function spell(code) {
    return String(code).replace(/-/g, "").split("").join(", ");
  }

  function say(text) {
    return new Promise(function (resolve) {
      if (!("speechSynthesis" in window)) return resolve();
      const utterance = new SpeechSynthesisUtterance(text);
      if (voice) utterance.voice = voice;
      utterance.lang = voice ? voice.lang : "en-US";
      utterance.rate = 0.9;
      utterance.onend = resolve;
      utterance.onerror = resolve;
      window.speechSynthesis.speak(utterance);
      setTimeout(resolve, 12000); // never block the queue if the engine stalls
    });
  }

  async function drain() {
    if (speaking) return;
    speaking = true;
    while (queue.length) {
      const item = queue.shift();
      await chime();
      for (let i = 0; i < ANNOUNCEMENT_REPETITIONS; i += 1) {
        await say(item.text);
        await new Promise(function (r) { setTimeout(r, 600); });
      }
    }
    speaking = false;
  }

  function announceCall(queueCode, roomName) {
    queue.push({
      text: "Now serving " + spell(queueCode) + ". Please proceed to " + roomName + ".",
    });
    drain();
  }

  window.Announcer = { unlock: unlock, announceCall: announceCall, spell: spell };
})();
