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