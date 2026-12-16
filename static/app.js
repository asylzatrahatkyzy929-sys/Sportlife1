document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll("[data-dialog]").forEach((button) => {
    button.addEventListener("click", () => {
      const dialog = document.getElementById(button.dataset.dialog);
      if (dialog && typeof dialog.showModal === "function") dialog.showModal();
    });
  });
  document.querySelectorAll("[data-close]").forEach((button) => {
    button.addEventListener("click", () => button.closest("dialog")?.close());
  });
  document.querySelectorAll("dialog").forEach((dialog) => {
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) dialog.close();
    });
  });
});

// Әкімші бейне жүктеу пішіні: файл таңдау және қазақша тексеру хабарламалары.
document.addEventListener("DOMContentLoaded", () => {
  const fileInput = document.getElementById("exercise-video-file");
  const fileStatus = document.getElementById("video-file-status");
  const uploadForm = fileInput?.closest("form");
  const uploadButton = document.getElementById("upload-submit");
  const feedback = document.getElementById("upload-feedback");
  const maxBytes = 100 * 1024 * 1024;
  const allowed = ["mp4", "webm", "mov"];

  fileInput?.addEventListener("change", () => {
    const file = fileInput.files?.[0];
    if (!file) {
      if (fileStatus) fileStatus.textContent = "Файл таңдалмады";
      return;
    }
    const ext = file.name.split(".").pop()?.toLowerCase();
    if (!allowed.includes(ext)) {
      fileInput.value = "";
      if (fileStatus) fileStatus.textContent = "Қате: MP4, WEBM немесе MOV файлын таңдаңыз.";
      if (feedback) feedback.textContent = "Таңдалған файл пішімі қолдау көрсетілмейді.";
      return;
    }
    if (file.size > maxBytes) {
      fileInput.value = "";
      if (fileStatus) fileStatus.textContent = "Қате: файл өлшемі 100 МБ-тан аспауы керек.";
      if (feedback) feedback.textContent = "Көлемі кішірек бейне файлын таңдаңыз.";
      return;
    }
    if (fileStatus) fileStatus.textContent = `Таңдалған файл: ${file.name}`;
    if (feedback) feedback.textContent = "";
  });

  uploadForm?.addEventListener("submit", (event) => {
    const file = fileInput?.files?.[0];
    if (!file) {
      event.preventDefault();
      if (feedback) feedback.textContent = "Алдымен жүктейтін бейне файлын таңдаңыз.";
      if (fileStatus) fileStatus.textContent = "Файл таңдалмады";
      fileInput?.focus();
      return;
    }
    if (file.size > maxBytes) {
      event.preventDefault();
      if (feedback) feedback.textContent = "Файл тым үлкен. 100 МБ-тан аспайтын бейне таңдаңыз.";
      return;
    }
    if (uploadButton) {
      uploadButton.disabled = true;
      uploadButton.textContent = "Жүктелуде...";
    }
    if (feedback) feedback.textContent = "Бейне жүктеліп, кітапханаға сақталуда. Бетті жаппаңыз.";
  });
});


// Барлық HTML пішіндеріндегі браузерлік тексеру хабарламаларын қазақша көрсету.
document.addEventListener("DOMContentLoaded", () => {
  const messageFor = (field) => {
    const label = field.closest("label")?.childNodes?.[0]?.textContent?.trim() || "Бұл өріс";
    if (field.validity.valueMissing) return `${label} өрісін толтырыңыз.`;
    if (field.validity.typeMismatch) {
      if (field.type === "email") return "Электрондық пошта мекенжайын дұрыс енгізіңіз.";
      return "Енгізілген мәннің пішімін тексеріңіз.";
    }
    if (field.validity.rangeUnderflow) return `Мәні ${field.min} санынан кем болмауы керек.`;
    if (field.validity.rangeOverflow) return `Мәні ${field.max} санынан аспауы керек.`;
    if (field.validity.tooShort) return `Кемінде ${field.minLength} таңба енгізіңіз.`;
    if (field.validity.tooLong) return `${field.maxLength} таңбадан артық енгізуге болмайды.`;
    if (field.validity.stepMismatch) return "Мәнді рұқсат етілген қадамға сай енгізіңіз.";
    if (field.validity.badInput) return "Сандық мәнді дұрыс енгізіңіз.";
    return "Енгізілген деректерді тексеріңіз.";
  };

  document.querySelectorAll("input, select, textarea").forEach((field) => {
    field.addEventListener("invalid", () => {
      field.setCustomValidity(messageFor(field));
    });
    const clearMessage = () => field.setCustomValidity("");
    field.addEventListener("input", clearMessage);
    field.addEventListener("change", clearMessage);
  });
});
