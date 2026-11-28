// What preview-page.js does with the Talk control where the page is plain
// HTTP: open the talk window in the change event, and close it on the next.
(function () {
  'use strict';
  const talk = document.getElementById('talk');
  const txt = document.getElementById('talk-t');
  const t0 = performance.now();
  const log = [];
  let relay = null;
  talk.addEventListener('change', () => {
    if (relay && relay.active()) { if (!talk.checked) relay.stop(); return; }
    if (!talk.checked) return;
    relay = window.MajesticTalkRelay.open({
      stream: 0,
      camera: document.getElementById('nav-share').dataset.camera,
      onMic: (s, why) => {
        log.push([+((performance.now() - t0) / 1000).toFixed(1), s, why]);
        talk.checked = s === 'on' || s === 'live' || s === 'window';
        txt.textContent = s === 'on' ? 'Talking' : s;
      },
    });
  });
  window.__talk = () => ({
    secure: window.isSecureContext,
    available: window.MajesticTalkRelay.available(),
    active: !!(relay && relay.active()),
    label: txt.textContent,
    checked: talk.checked,
    log: log,
  });
})();
