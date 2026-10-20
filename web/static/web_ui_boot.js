if (sessionStorage.getItem("ws-nav-loading") === "1" || /^\/shops\/\d+\//.test(location.pathname)) {
  document.documentElement.classList.add("is-app-loading", "is-app-busy");
}
