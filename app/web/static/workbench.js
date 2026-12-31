// Keep login inert until all application modules have initialized.
const form = document.getElementById("login-form");
const button = form.querySelector("button");
const notice = document.getElementById("login-status");
form.addEventListener("submit", event => event.preventDefault());
import("./workspace.js").then(() => {
  button.disabled = false;
}).catch(error => {
  const loginView = document.getElementById("login-view");
  if (loginView) loginView.hidden = false;
  button.disabled = true;
  notice.textContent = "工作台加载失败，请检查部署是否完整并重启 Web 服务，然后刷新页面。";
  notice.dataset.state = "error";
  console.error("Workbench initialization failed", error);
});
