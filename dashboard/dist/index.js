(function () {
  "use strict";
  const SDK = window.__HERMES_PLUGIN_SDK__;
  const REG = window.__HERMES_PLUGINS__;
  if (!SDK || !REG) return;
  const React = SDK.React;
  const useMemo = SDK.hooks.useMemo;
  function ProfileControlPage() {
    const src = useMemo(function () { return "/api/plugins/profile-control/"; }, []);
    return React.createElement(
      "div",
      { style: { position: "absolute", inset: 0, display: "flex", flexDirection: "column", background: "#0A1428", overflow: "hidden" } },
      React.createElement("iframe", {
        title: "Hermes Profile Control",
        src: src,
        style: { border: 0, width: "100%", height: "100%", flex: 1, background: "#F4F0E6" },
        allow: "clipboard-read; clipboard-write",
      })
    );
  }
  REG.register("profile-control", ProfileControlPage);
})();
