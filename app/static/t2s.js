/* 繁簡通搜：把繁體字統一轉為簡體後再比對（查詢與標題同時轉換） */
(() => {
  let map = {};
  const T2S = {
    ready: fetch("/static/t2s.json?v=1").then((r) => r.json()).then((m) => { map = m; }).catch(() => {}),
    norm(s) {
      s = String(s || "").toLowerCase();
      let out = "";
      for (const ch of s) out += map[ch] || ch;
      return out;
    },
    // 去掉開頭「佛說」（CBETA 經名多省略，如《七佛經》）
    core(s) { return T2S.norm(s).replace(/^佛说/, ""); },
  };
  window.T2S = T2S;
})();
