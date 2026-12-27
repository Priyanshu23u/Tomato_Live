import { apiFetch, clearSession, getToken, getUserInfo, setSession, showToast } from "./api.js";

const ROLE_HOME = {
  customer: "/customer.html",
  restaurant: "/restaurant.html",
  rider: "/rider.html",
  admin: "/admin.html",
};

export function requireAuth(allowedRoles = null) {
  const token = getToken();
  const user = getUserInfo();
  if (!token || !user) {
    window.location.href = "/login.html";
    return null;
  }
  if (allowedRoles && !allowedRoles.includes(user.role)) {
    window.location.href = ROLE_HOME[user.role] || "/index.html";
    return null;
  }
  return user;
}

export function bindLogout(buttonId = "logout-btn") {
  const btn = document.getElementById(buttonId);
  if (btn) {
    btn.addEventListener("click", () => {
      clearSession();
      window.location.href = "/login.html";
    });
  }
}

export function initAuthPage(mode) {
  const form = document.getElementById("auth-form");
  const errBox = document.getElementById("auth-error");
  const submitBtn = document.getElementById("auth-submit");
  const togglePwd = document.getElementById("toggle-password");
  const pwdInput = document.getElementById("password");

  if (togglePwd && pwdInput) {
    togglePwd.addEventListener("click", () => {
      pwdInput.type = pwdInput.type === "password" ? "text" : "password";
    });
  }

  if (!form) return;
  let submitting = false;
  const originalBtnText = submitBtn ? submitBtn.textContent : "";

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (submitting) return;
    submitting = true;
    errBox.classList.add("d-none");
    if (submitBtn) {
      submitBtn.disabled = true;
      submitBtn.textContent = mode === "register" ? "Creating Account..." : "Signing In...";
    }

    try {
      const email = document.getElementById("email").value.trim();
      const password = pwdInput.value;

      if (mode === "register") {
        const full_name = document.getElementById("full_name").value.trim();
        const role = document.getElementById("role").value;
        await apiFetch("/api/v1/auth/register", {
          method: "POST",
          auth: false,
          body: { email, password, full_name, role },
        });
        showToast("Account created! Signing you in...");
        if (submitBtn) submitBtn.textContent = "Signing In...";
      }

      const loginData = await apiFetch("/api/v1/auth/login", {
        method: "POST",
        auth: false,
        body: { email, password },
      });
      const me = await apiFetch("/api/v1/auth/me", {
        headers: { Authorization: `Bearer ${loginData.access_token}` },
      });
      setSession(loginData.access_token, me);
      window.location.href = ROLE_HOME[me.role] || "/index.html";
    } catch (err) {
      errBox.textContent = err.detail || "Authentication failed";
      errBox.classList.remove("d-none");
      submitting = false;
      if (submitBtn) {
        submitBtn.disabled = false;
        submitBtn.textContent = originalBtnText;
      }
    }
  });
}
