// Submit a control's form as soon as its value changes. An inline onchange handler
// would be blocked by the Content Security Policy. Without JavaScript, the form's
// submit button does the same.
document.querySelectorAll("[data-autosubmit]").forEach((control) => {
  control.addEventListener("change", () => control.form.requestSubmit());
});
