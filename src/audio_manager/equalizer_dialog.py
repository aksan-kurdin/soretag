import json

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from audio_manager.ffmpeg_player import (
    EQUALIZER_FREQUENCIES,
    EQUALIZER_PRESETS,
    build_equalizer_filter,
)
from audio_manager.interaction_preferences import ask_question


CUSTOM_PRESETS_KEY = "equalizer/custom_presets"


def validate_equalizer_gains(values: object) -> tuple[int, ...]:
    if not isinstance(values, (list, tuple)):
        raise ValueError("An equalizer preset must contain ten integer gains.")
    if len(values) != len(EQUALIZER_FREQUENCIES):
        raise ValueError("An equalizer preset must contain ten integer gains.")
    normalized: list[int] = []
    for value in values:
        if type(value) is int:
            normalized.append(value)
        elif isinstance(value, str):
            try:
                normalized.append(int(value.strip()))
            except ValueError as exc:
                raise ValueError(
                    "An equalizer preset must contain ten integer gains."
                ) from exc
        else:
            raise ValueError("An equalizer preset must contain ten integer gains.")
    gains = tuple(normalized)
    build_equalizer_filter(gains)
    return gains


def load_custom_equalizer_presets(
    settings: QSettings,
) -> dict[str, tuple[int, ...]]:
    raw = settings.value(CUSTOM_PRESETS_KEY, "{}")
    try:
        stored = json.loads(raw) if isinstance(raw, str) else raw
    except json.JSONDecodeError as exc:
        raise ValueError("Saved custom equalizer presets contain invalid JSON.") from exc
    if not isinstance(stored, dict):
        raise ValueError("Saved custom equalizer presets must be a name-to-gains map.")

    presets: dict[str, tuple[int, ...]] = {}
    reserved_names = {name.casefold() for name in EQUALIZER_PRESETS}
    reserved_names.add("custom")
    for raw_name, raw_gains in stored.items():
        name = str(raw_name).strip()
        if not name or name.casefold() in reserved_names:
            raise ValueError(f"Invalid custom equalizer preset name: {raw_name}")
        presets[name] = validate_equalizer_gains(raw_gains)
    return presets


class EqualizerDialog(QDialog):
    presetApplied = Signal(object)
    gainsChanged = Signal(object)

    def __init__(
        self,
        gains: tuple[int, ...],
        parent: QWidget | None = None,
        custom_presets: dict[str, tuple[int, ...]] | None = None,
        settings: QSettings | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Equalizer 10 Band")
        self.setMinimumWidth(720)
        self._updating_preset = False
        self.settings = settings if settings is not None else QSettings()
        if custom_presets is None:
            try:
                self.custom_presets = load_custom_equalizer_presets(self.settings)
            except ValueError as exc:
                QMessageBox.warning(
                    self,
                    "Custom Equalizer Presets",
                    f"Could not load saved presets:\n{exc}",
                )
                self.custom_presets = {}
        else:
            self.custom_presets = dict(custom_presets)

        self.preset_combo = QComboBox()
        self._refresh_preset_combo()
        self.preset_combo.currentTextChanged.connect(self._preset_changed)
        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("Preset"))
        preset_row.addWidget(self.preset_combo)
        preset_row.addStretch(1)

        self.sliders: list[QSlider] = []
        self.value_labels: list[QLabel] = []
        bands = QGridLayout()
        for index, frequency in enumerate(EQUALIZER_FREQUENCIES):
            slider = QSlider(Qt.Orientation.Vertical)
            slider.setRange(-12, 12)
            slider.setTickPosition(QSlider.TickPosition.TicksBothSides)
            slider.setTickInterval(6)
            slider.setValue(gains[index])
            slider.valueChanged.connect(
                lambda value, band=index: self._gain_changed(band, value)
            )
            slider.sliderReleased.connect(self._gain_released)
            value_label = QLabel(f"{gains[index]:+d} dB")
            value_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            band_label = QLabel(
                f"{frequency} Hz" if frequency < 1000 else f"{frequency // 1000} kHz"
            )
            band_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            bands.addWidget(value_label, 0, index)
            bands.addWidget(slider, 1, index, alignment=Qt.AlignmentFlag.AlignHCenter)
            bands.addWidget(band_label, 2, index)
            self.sliders.append(slider)
            self.value_labels.append(value_label)

        self.save_custom_button = QPushButton("Save Custom…")
        self.save_custom_button.clicked.connect(self._save_custom_preset)
        self.rename_custom_button = QPushButton("Rename…")
        self.rename_custom_button.clicked.connect(self._rename_custom_preset)
        self.delete_custom_button = QPushButton("Delete")
        self.delete_custom_button.clicked.connect(self._delete_custom_preset)
        custom_buttons = QHBoxLayout()
        custom_buttons.addWidget(self.save_custom_button)
        custom_buttons.addWidget(self.rename_custom_button)
        custom_buttons.addWidget(self.delete_custom_button)
        custom_buttons.addStretch(1)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(preset_row)
        layout.addLayout(bands)
        layout.addLayout(custom_buttons)
        layout.addWidget(self.buttons)
        self._set_preset_name(gains)

    @property
    def selected_preset(self) -> str:
        return self.preset_combo.currentText()

    def gains(self) -> tuple[int, ...]:
        return tuple(slider.value() for slider in self.sliders)

    def _refresh_preset_combo(self, selected: str = "FLAT") -> None:
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        self.preset_combo.addItems(
            (*EQUALIZER_PRESETS, *self.custom_presets, "CUSTOM")
        )
        self.preset_combo.setCurrentText(selected)
        self.preset_combo.blockSignals(False)
        self._update_custom_buttons()

    def _preset_changed(self, name: str) -> None:
        preset = EQUALIZER_PRESETS.get(name, self.custom_presets.get(name))
        if preset is None:
            self._update_custom_buttons()
            return
        self._updating_preset = True
        try:
            for slider, gain in zip(self.sliders, preset):
                slider.setValue(gain)
        finally:
            self._updating_preset = False
        self.presetApplied.emit(preset)
        self._update_custom_buttons()

    def _gain_changed(self, band: int, value: int) -> None:
        self.value_labels[band].setText(f"{value:+d} dB")
        if self._updating_preset:
            return
        if self.preset_combo.currentText() != "CUSTOM":
            self.preset_combo.blockSignals(True)
            self.preset_combo.setCurrentText("CUSTOM")
            self.preset_combo.blockSignals(False)
        if not self.sliders[band].isSliderDown():
            self.gainsChanged.emit(self.gains())
        self._update_custom_buttons()

    def _gain_released(self) -> None:
        if not self._updating_preset:
            self.gainsChanged.emit(self.gains())

    def _set_preset_name(self, gains: tuple[int, ...]) -> None:
        name = next(
            (
                preset_name
                for preset_name, values in (
                    *EQUALIZER_PRESETS.items(),
                    *self.custom_presets.items(),
                )
                if values == gains
            ),
            "CUSTOM",
        )
        self.preset_combo.setCurrentText(name)

    def _update_custom_buttons(self) -> None:
        if not hasattr(self, "rename_custom_button"):
            return
        is_saved_custom = self.preset_combo.currentText() in self.custom_presets
        self.rename_custom_button.setEnabled(is_saved_custom)
        self.delete_custom_button.setEnabled(is_saved_custom)

    def _save_custom_preset(self) -> None:
        name, accepted = QInputDialog.getText(
            self,
            "Save Custom Equalizer",
            "Preset name:",
        )
        name = name.strip()
        if not accepted or not name:
            return
        if name.casefold() in {item.casefold() for item in EQUALIZER_PRESETS} | {
            "custom"
        }:
            QMessageBox.warning(
                self,
                "Preset Name Reserved",
                "Choose a name that is not used by a built-in preset.",
            )
            return

        existing_name = next(
            (
                preset_name
                for preset_name in self.custom_presets
                if preset_name.casefold() == name.casefold()
            ),
            None,
        )
        if existing_name is not None:
            answer = ask_question(
                self,
                "Replace Custom Preset?",
                f"Replace the saved preset “{existing_name}” with the current gains?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
                destructive=True,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            name = existing_name

        updated = dict(self.custom_presets)
        updated[name] = self.gains()
        if self._store_custom_presets(updated):
            self._refresh_preset_combo(name)

    def _rename_custom_preset(self) -> None:
        old_name = self.preset_combo.currentText()
        if old_name not in self.custom_presets:
            return
        new_name, accepted = QInputDialog.getText(
            self,
            "Rename Custom Equalizer",
            "Preset name:",
            text=old_name,
        )
        new_name = new_name.strip()
        if not accepted or not new_name or new_name == old_name:
            return
        reserved_names = {name.casefold() for name in EQUALIZER_PRESETS} | {"custom"}
        if new_name.casefold() in reserved_names or any(
            name.casefold() == new_name.casefold() and name != old_name
            for name in self.custom_presets
        ):
            QMessageBox.warning(
                self,
                "Preset Name Unavailable",
                "That name is already in use.",
            )
            return
        updated = {
            (new_name if name == old_name else name): values
            for name, values in self.custom_presets.items()
        }
        if self._store_custom_presets(updated):
            self._refresh_preset_combo(new_name)

    def _delete_custom_preset(self) -> None:
        name = self.preset_combo.currentText()
        if name not in self.custom_presets:
            return
        answer = ask_question(
            self,
            "Delete Custom Preset?",
            f"Delete the saved preset “{name}”?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
            destructive=True,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        updated = dict(self.custom_presets)
        del updated[name]
        if self._store_custom_presets(updated):
            self._refresh_preset_combo("CUSTOM")

    def _store_custom_presets(
        self,
        presets: dict[str, tuple[int, ...]],
    ) -> bool:
        serialized = json.dumps(
            {name: list(values) for name, values in presets.items()},
            ensure_ascii=False,
        )
        self.settings.setValue(CUSTOM_PRESETS_KEY, serialized)
        self.settings.sync()
        if self.settings.status() != QSettings.Status.NoError:
            QMessageBox.critical(
                self,
                "Could Not Save Equalizer Presets",
                "Windows settings storage reported an error while saving presets.",
            )
            return False
        self.custom_presets = presets
        return True
