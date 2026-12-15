console.log(
    "Attendance System Loaded"
);

const dayOffModes = document.querySelectorAll('input[name="day-off-mode"]');
const monthlyDayOffPanel = document.getElementById("monthly-day-off-panel");
const oneTimeDayOffPanel = document.getElementById("one-time-day-off-panel");

if (dayOffModes.length && monthlyDayOffPanel && oneTimeDayOffPanel) {
    dayOffModes.forEach((mode) => {
        mode.addEventListener("change", () => {
            const showMonthly = mode.value === "monthly" && mode.checked;
            monthlyDayOffPanel.hidden = !showMonthly;
            oneTimeDayOffPanel.hidden = showMonthly;
        });
    });
}

const pendingDraftKey = "attendance.pendingDraft";
try {
    const submittedDraftKey = sessionStorage.getItem(pendingDraftKey);
    if (submittedDraftKey) {
        if (document.querySelector(".alert-success")) {
            localStorage.removeItem(submittedDraftKey);
        }
        sessionStorage.removeItem(pendingDraftKey);
    }
} catch (error) {
    console.warn("Could not clean up the submitted form draft.", error);
}

document.querySelectorAll("form[data-draft-user]").forEach((form) => {
    const userId = form.dataset.draftUser;
    const action = new URL(form.action, window.location.href);
    const draftKey = [
        "attendance.formDraft",
        encodeURIComponent(userId),
        encodeURIComponent(`${window.location.pathname}:${action.pathname}${action.search}`),
    ].join(":");
    const controls = Array.from(form.elements).filter((control) => {
        return control.name &&
            ["INPUT", "SELECT", "TEXTAREA"].includes(control.tagName) &&
            !["hidden", "password", "file", "submit", "button", "reset", "image"]
                .includes(control.type);
    });

    if (!controls.length) {
        return;
    }

    const status = document.createElement("div");
    status.className = "alert alert-info py-2 mb-3";
    status.setAttribute("role", "status");
    form.insertBefore(status, form.firstChild);

    const saveDraft = () => {
        const draft = controls.map((control) => ({
            name: control.name,
            type: control.type,
            value: control.value,
            checked: control.checked,
        }));
        try {
            localStorage.setItem(draftKey, JSON.stringify(draft));
            status.textContent =
                "Draft saved in this browser. Click Save to store it in the app.";
        } catch (error) {
            status.className = "alert alert-warning py-2 mb-3";
            status.textContent =
                "This browser could not save a draft. Please submit the form before leaving.";
        }
    };

    const showRestoreOption = (draft) => {
        status.textContent = "An unsaved draft is available in this browser. ";

        const restoreButton = document.createElement("button");
        restoreButton.className = "btn btn-sm btn-primary me-2";
        restoreButton.type = "button";
        restoreButton.textContent = "Restore draft";
        restoreButton.addEventListener("click", () => {
            draft.forEach((savedControl, index) => {
                const control = controls[index];
                if (!control || control.name !== savedControl.name ||
                    control.type !== savedControl.type) {
                    return;
                }
                if (control.type === "checkbox" || control.type === "radio") {
                    control.checked = savedControl.checked;
                } else {
                    control.value = savedControl.value;
                }
            });
            status.textContent =
                "Draft restored. Changes continue to save in this browser.";
        });

        const discardButton = document.createElement("button");
        discardButton.className = "btn btn-sm btn-outline-secondary";
        discardButton.type = "button";
        discardButton.textContent = "Discard draft";
        discardButton.addEventListener("click", () => {
            localStorage.removeItem(draftKey);
            status.textContent = "Saved draft discarded.";
        });

        status.append(restoreButton, discardButton);
    };

    let savedDraft = null;
    try {
        const serializedDraft = localStorage.getItem(draftKey);
        savedDraft = serializedDraft ? JSON.parse(serializedDraft) : null;
    } catch (error) {
        status.className = "alert alert-warning py-2 mb-3";
        status.textContent = "A saved draft could not be read in this browser.";
    }

    if (Array.isArray(savedDraft) && savedDraft.length) {
        showRestoreOption(savedDraft);
    } else {
        status.textContent =
            "Drafts are saved in this browser as you type. Click Save to store changes in the app.";
    }

    form.addEventListener("input", saveDraft);
    form.addEventListener("change", saveDraft);
    form.addEventListener("submit", () => {
        saveDraft();
        try {
            sessionStorage.setItem(pendingDraftKey, draftKey);
        } catch (error) {
            status.className = "alert alert-warning py-2 mb-3";
            status.textContent =
                "Draft cleanup is unavailable; discard this draft manually after saving.";
        }
    });
});