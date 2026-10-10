const form = document.querySelector("#loginForm");
const email = document.querySelector("#email");
const password = document.querySelector("#password");
const loginButton = document.querySelector("#loginButton");
const loginError = document.querySelector("#loginError");
const togglePassword = document.querySelector("#togglePassword");

togglePassword.addEventListener("click", () => {
  const visible = password.type === "text";
  password.type = visible ? "password" : "text";
  togglePassword.textContent = visible ? "Show" : "Hide";
  togglePassword.setAttribute("aria-label", visible ? "Show password" : "Hide password");
  togglePassword.setAttribute("aria-pressed", String(!visible));
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  loginError.hidden = true;
  if (!form.reportValidity()) {
    window.WorkspaceUI?.stopPage();
    return;
  }
  loginButton.disabled = true;
  window.WorkspaceUI?.startPage();
  let redirected = false;
  try {
    const response = await fetch("/api/auth/login", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email: email.value.trim(), password: password.value }),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.error || "Unable to log in.");
    redirected = true;
    window.location.assign("/dashboard");
  } catch (error) {
    loginError.textContent = error instanceof Error ? error.message : String(error);
    loginError.hidden = false;
    password.focus();
  } finally {
    if (!redirected) {
      loginButton.disabled = false;
      window.WorkspaceUI?.stopPage();
    }
  }
});
