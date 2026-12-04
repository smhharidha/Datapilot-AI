const sidebar = document.getElementById("dashboard-sidebar");
const menuButton = document.querySelector("[data-sidebar-toggle]");
const closeButton = document.querySelector("[data-sidebar-close]");

function setSidebarOpen(isOpen) {
  document.body.classList.toggle("sidebar-open", isOpen);
  if (menuButton) {
    menuButton.setAttribute("aria-expanded", String(isOpen));
    menuButton.setAttribute(
      "aria-label",
      isOpen ? "Close navigation" : "Open navigation",
    );
  }
}

if (sidebar && menuButton && closeButton) {
  menuButton.addEventListener("click", () => {
    setSidebarOpen(!document.body.classList.contains("sidebar-open"));
  });
  closeButton.addEventListener("click", () => setSidebarOpen(false));
  sidebar.querySelectorAll("a").forEach((link) => {
    link.addEventListener("click", () => setSidebarOpen(false));
  });
}

const profileWidget = document.querySelector("[data-profile-widget]");
const profileToggle = document.querySelector("[data-profile-toggle]");
const profilePopover = document.getElementById("profile-popover");
const profileClose = document.querySelector("[data-profile-close]");
const profilePhotoInput = document.querySelector("[data-profile-photo-input]");
const profilePhotoPreview = document.querySelector("[data-profile-photo-preview]");
const profilePhotoInitial = document.querySelector("[data-profile-photo-initial]");
const profilePhotoStatus = document.querySelector("[data-profile-photo-status]");
const profilePhotoSubmit = document.querySelector("[data-profile-photo-submit]");
let profilePhotoPreviewUrl = null;

function positionProfilePopover() {
  if (!profilePopover || profilePopover.hidden || !profileToggle) return;

  const triggerRect = profileToggle.getBoundingClientRect();
  const popoverWidth = profilePopover.offsetWidth;
  const popoverHeight = profilePopover.offsetHeight;
  const left = Math.max(
    12,
    Math.min(triggerRect.left, window.innerWidth - popoverWidth - 12),
  );
  const above = triggerRect.top - popoverHeight - 8;
  const top = above >= 12
    ? above
    : Math.max(12, Math.min(triggerRect.bottom + 8, window.innerHeight - popoverHeight - 12));
  profilePopover.style.left = `${left}px`;
  profilePopover.style.top = `${top}px`;
}

function setProfilePopoverOpen(isOpen) {
  if (!profilePopover || !profileToggle) return;
  profilePopover.hidden = !isOpen;
  profileToggle.setAttribute("aria-expanded", String(isOpen));
  if (isOpen) {
    positionProfilePopover();
  }
}

if (profileWidget && profileToggle && profilePopover) {
  profileToggle.addEventListener("click", () => {
    setProfilePopoverOpen(profilePopover.hidden);
  });
  profileClose?.addEventListener("click", () => {
    setProfilePopoverOpen(false);
    profileToggle.focus();
  });
  document.addEventListener("click", (event) => {
    if (!profileWidget.contains(event.target)) setProfilePopoverOpen(false);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !profilePopover.hidden) {
      setProfilePopoverOpen(false);
      profileToggle.focus();
    }
  });
  window.addEventListener("resize", positionProfilePopover);
  sidebar?.addEventListener("scroll", positionProfilePopover);
}

profilePhotoInput?.addEventListener("change", () => {
  const file = profilePhotoInput.files?.[0];
  if (profilePhotoPreviewUrl) URL.revokeObjectURL(profilePhotoPreviewUrl);
  profilePhotoPreviewUrl = null;
  profilePhotoSubmit.disabled = !file;
  if (!file) return;

  profilePhotoPreviewUrl = URL.createObjectURL(file);
  profilePhotoPreview.src = profilePhotoPreviewUrl;
  profilePhotoPreview.hidden = false;
  profilePhotoInitial.hidden = true;
  profilePhotoStatus.textContent = `${file.name} — preview ready. Save to apply it.`;
});

document.querySelectorAll("form[data-confirm]").forEach((form) => {
  form.addEventListener("submit", (event) => {
    if (!window.confirm(form.dataset.confirm)) event.preventDefault();
  });
});
