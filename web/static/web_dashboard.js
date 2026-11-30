const logoutButton = document.querySelector("#logoutButton");
const addShopButton = document.querySelector("#addShopButton");
const addShopDialog = document.querySelector("#addShopDialog");
const addShopForm = document.querySelector("#addShopForm");
const addShopError = document.querySelector("#addShopError");
const credentials = document.querySelector("#newShopCredentials");
let createdShop = null;

function openAddShopDialog() {
  addShopForm.hidden = false;
  credentials.hidden = true;
  addShopError.hidden = true;
  addShopDialog.showModal();
  document.querySelector("#newShopName").focus();
}

addShopButton.addEventListener("click", openAddShopDialog);

document.querySelector("#closeAddShop").addEventListener("click", () => addShopDialog.close());

addShopForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const submit = document.querySelector("#createShopButton");
  submit.disabled = true;
  addShopError.hidden = true;
  try {
    const response = await fetch("/api/shops/create", {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: document.querySelector("#newShopName").value.trim(),
        marketplaceId: document.querySelector("#newShopMarketplace").value,
      }),
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(payload.error || `Unable to create the shop (HTTP ${response.status})`);
    }
    createdShop = payload;
    document.querySelector("#createdShopId").textContent = String(payload.shopId);
    document.querySelector("#createdShopToken").textContent = payload.shopToken;
    document.querySelector("#continueOnboarding").href = payload.onboardingUrl;
    addShopForm.hidden = true;
    credentials.hidden = false;
  } catch (error) {
    addShopError.textContent = error.message;
    addShopError.hidden = false;
  } finally {
    submit.disabled = false;
  }
});

document.querySelector("#copyShopCredentials").addEventListener("click", async (event) => {
  if (!createdShop) return;
  const text = `Shop ID: ${createdShop.shopId}\nShop token: ${createdShop.shopToken}`;
  try {
    await navigator.clipboard.writeText(text);
    event.currentTarget.textContent = "Copied";
  } catch (_error) {
    addShopError.textContent = "Copy is unavailable. Select and copy the token shown above.";
    addShopError.hidden = false;
  }
});

logoutButton.addEventListener("click", async () => {
  logoutButton.disabled = true;
  try {
    await fetch("/api/auth/logout", {
      method: "POST",
      credentials: "same-origin",
    });
  } finally {
    window.location.replace("/login");
  }
});

if (new URLSearchParams(window.location.search).get("addShop") === "1") {
  openAddShopDialog();
}
