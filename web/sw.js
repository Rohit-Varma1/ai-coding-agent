// ai's own notifications (webpush.py, 2026-11-18): shown with ai's name and mark instead of ntfy's green icon.
// A push carries {title, body, icon, image, url, tag, actions: [{label, url} | {label, post}]}.
const SW_VERSION = 5;  // 2: understands {clear, before} (remote.SW_CLEARS); 3: replaced one Chrome forgot (left a blank one: undone in 4); 5: silent, close_after (remote.SW_CLOSES) and seq. Tell ai, so only phones that do get clears.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(Promise.all([self.clients.claim(), sayVersion()])));
let said = false;
const SEQ = {};  // {tag: the highest phone queue number shown}, while this worker lives (the notifications say it too)
function sayVersion() {  // once per worker start; again on a later push if it didn't get through
  if (said) return Promise.resolve();
  return self.registration.pushManager.getSubscription().then(s => s && fetch("/api/push/sw", {
    method: "POST", credentials: "include", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({endpoint: s.endpoint, v: SW_VERSION})}).then(r => { said = r.ok; })).catch(() => null);
}

self.addEventListener("push", e => {
  let d = {};
  try { d = e.data ? e.data.json() : {}; } catch (err) { d = {title: "ai", body: e.data ? e.data.text() : ""}; }
  if (d.clear) {  // he answered that chat (remote.clear_push): close its notifications shown before the answer
    const before = (d.before || 0) * 1000, reg = self.registration;
    // only what Chrome still knows is closed: the 12:33 try (show one under the same tag and close it, for those Chrome
    // forgot after a restart) left a blank "ai" notification on his Pixel whenever nothing was there (2026-11-22)
    e.waitUntil(reg.getNotifications({tag: d.clear}).then(list => {
      for (const n of list) if (!before || !n.timestamp || n.timestamp <= before) n.close();
    }));
    return;
  }
  e.waitUntil(sayVersion());
  const actions = (d.actions || []).slice(0, 2);  // Android Chrome shows two buttons
  const reg = self.registration;
  // the phone queue's pushes carry a number per device (seq, phonequeue.tick): pushes can arrive out of order, so one
  // older than a notification already under its tag (or than the last one this worker saw) shows, replaces and closes
  // nothing: a late "free" never closes the newer queue, a late update never brings back an older list
  const seq = +d.seq || 0, tag = d.tag || "";
  // compared and set at once, before anything waits (C4): two pushes handled at the same time can't lower SEQ, and an
  // older one sees the newer's number however their getNotifications calls come back
  if (seq && tag) {
    if ((SEQ[tag] || 0) > seq) return;
    SEQ[tag] = Math.max(SEQ[tag] || 0, seq);
  }
  const outdone = () => !!seq && !!tag && (SEQ[tag] || 0) > seq;  // a newer push came in meanwhile
  const newer = !seq || !tag ? Promise.resolve(false) :
    reg.getNotifications({tag}).then(list => list.some(n => (+(n.data && n.data.seq) || 0) > seq)).catch(() => false);
  e.waitUntil(newer.then(skip => {
    if (skip || outdone()) return null;  // looked at again right before showing
    const shown = reg.showNotification(d.title || "ai", {
      body: d.body || "",
      icon: d.icon || "/icon-192.png",          // beside the text: the project's own icon
      badge: "/badge.png",                       // the status bar and the header: ai's mark, not ntfy's
      image: d.image || undefined,
      tag: d.tag || undefined,
      renotify: !!d.tag && d.renotify !== false && !d.silent,  // the phone queue's update replaces it without a second buzz
      silent: !!d.silent,                        // and makes none even when it shows as a new one (the last was swiped)
      timestamp: d.at ? d.at * 1000 : Date.now(),
      data: {url: d.url || "/", actions, seq},
      actions: actions.map((a, i) => ({action: "a" + i, title: a.label})),
    });
    // the phone queue's "free" one closes itself after a few seconds: inside the push's own waitUntil, so it's a shown
    // notification (never one of Chrome's counted silent pushes); only that one, never a newer one under the same tag
    if (!d.close_after) return shown;
    return shown.then(() => new Promise(r => setTimeout(r, Math.min(d.close_after, 10) * 1000)))
      .then(() => outdone() ? [] : reg.getNotifications({tag: d.tag || undefined}))
      .then(list => { if (outdone()) return;  // a newer push replaces it under the tag: nothing to close here
        for (const n of list) {
          const ns = +(n.data && n.data.seq) || 0;
          if (seq ? ns <= seq : (!d.at || !n.timestamp || n.timestamp <= d.at * 1000)) n.close();
        } });
  }).catch(() => null));
});

self.addEventListener("notificationclick", e => {
  const n = e.notification, d = n.data || {};
  n.close();
  const a = e.action ? (d.actions || [])[Number(e.action.slice(1))] : null;
  if (a && a.post) {  // an answer or Tomorrow: sent in the background, a receipt notification follows
    e.waitUntil(fetch(a.post, {method: "POST", credentials: "include"}).catch(() => null));
    return;
  }
  const url = new URL((a && a.url) || d.url || "/", self.location.origin).href;
  e.waitUntil(self.clients.matchAll({type: "window", includeUncontrolled: true}).then(list => {
    for (const c of list) {
      if (c.url.startsWith(self.location.origin) && "navigate" in c) return c.navigate(url).then(w => (w || c).focus());
    }
    return self.clients.openWindow(url);
  }));
});
