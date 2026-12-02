from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from audio_manager.text_case import DEFAULT_PROTECTED_TERMS


class PreferencesDialog(QDialog):
    def __init__(
        self,
        column_headers: tuple[str, ...],
        visible_columns: set[int],
        parent: QWidget | None = None,
        acoustid_client_key: str = "",
        acoustid_user_key: str = "",
        fpcalc_path: str = "",
        protected_terms: list[str] | None = None,
        advance_after_save: bool = True,
        show_confirmations: bool = True,
        show_success_dialogs: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Preferences")
        self.setMinimumWidth(440)

        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        columns_tab = QWidget()
        columns_layout = QVBoxLayout(columns_tab)
        columns_layout.addWidget(
            QLabel("Choose which track-list columns are visible:")
        )
        self.column_checkboxes: dict[int, QCheckBox] = {}
        for column, header in enumerate(column_headers):
            checkbox = QCheckBox(header)
            checkbox.setChecked(column in visible_columns)
            checkbox.toggled.connect(self._update_ok_button)
            self.column_checkboxes[column] = checkbox
            columns_layout.addWidget(checkbox)

        self.restore_defaults_button = QPushButton("Show All Columns")
        self.restore_defaults_button.clicked.connect(self._show_all_columns)
        columns_layout.addWidget(self.restore_defaults_button)
        columns_layout.addStretch(1)
        self.tabs.addTab(columns_tab, "Visible Fields")

        acoustid_group = QGroupBox("Fingerprint lookup (AcoustID)")
        acoustid_layout = QFormLayout(acoustid_group)
        self.acoustid_client_key_input = QLineEdit(acoustid_client_key)
        self.acoustid_client_key_input.setClearButtonEnabled(True)
        self.acoustid_client_key_input.setPlaceholderText("Application API key")
        self.acoustid_user_key_input = QLineEdit(acoustid_user_key)
        self.acoustid_user_key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.acoustid_user_key_input.setClearButtonEnabled(True)
        self.acoustid_user_key_input.setPlaceholderText(
            "Required by AcoustID from 1 January 2027"
        )
        self.fpcalc_path_input = QLineEdit(fpcalc_path)
        self.fpcalc_path_input.setPlaceholderText(
            "fpcalc.exe path, or leave empty to search PATH"
        )
        self.fpcalc_browse_button = QPushButton("Browse…")
        self.fpcalc_browse_button.clicked.connect(self._browse_fpcalc)
        fpcalc_row = QHBoxLayout()
        fpcalc_row.addWidget(self.fpcalc_path_input, 1)
        fpcalc_row.addWidget(self.fpcalc_browse_button)
        acoustid_layout.addRow("Application key", self.acoustid_client_key_input)
        acoustid_layout.addRow("User key", self.acoustid_user_key_input)
        acoustid_layout.addRow("fpcalc.exe", fpcalc_row)
        acoustid_help = QLabel(
            'Get an application key from <a href="https://acoustid.org/new-application">'
            'AcoustID</a> and get <a href="https://acoustid.org/chromaprint">'
            "Chromaprint's fpcalc.exe</a>. Only the "
            "fingerprint and duration are sent for lookup."
        )
        acoustid_help.setWordWrap(True)
        acoustid_help.setOpenExternalLinks(True)
        acoustid_layout.addRow(acoustid_help)
        fingerprint_tab = QWidget()
        fingerprint_layout = QVBoxLayout(fingerprint_tab)
        fingerprint_layout.addWidget(acoustid_group)
        fingerprint_layout.addStretch(1)
        self.tabs.addTab(fingerprint_tab, "Fingerprint Lookup")

        filename_tags_tab = QWidget()
        filename_tags_layout = QVBoxLayout(filename_tags_tab)
        filename_tags_layout.addWidget(
            QLabel(
                "Keep these words or phrases in their listed capitalization "
                "when suggesting proper text. Enter one per line."
            )
        )
        self.protected_terms_input = QPlainTextEdit()
        self.protected_terms_input.setPlaceholderText("AC/DC\nDJ\niTunes")
        self.protected_terms_input.setPlainText(
            "\n".join(
                DEFAULT_PROTECTED_TERMS
                if protected_terms is None
                else protected_terms
            )
        )
        filename_tags_layout.addWidget(self.protected_terms_input)
        filename_tags_layout.addStretch(1)
        self.tabs.addTab(filename_tags_tab, "Filename → Tags")

        behavior_tab = QWidget()
        behavior_layout = QVBoxLayout(behavior_tab)
        self.advance_after_save_checkbox = QCheckBox(
            "Move to the next track after saving tags"
        )
        self.advance_after_save_checkbox.setChecked(advance_after_save)
        behavior_layout.addWidget(self.advance_after_save_checkbox)
        self.show_confirmations_checkbox = QCheckBox(
            "Show confirmation dialogs"
        )
        self.show_confirmations_checkbox.setChecked(show_confirmations)
        behavior_layout.addWidget(self.show_confirmations_checkbox)
        confirmation_note = QLabel(
            "Confirmations for destructive actions, such as deleting files or "
            "clearing tags, are always shown."
        )
        confirmation_note.setWordWrap(True)
        behavior_layout.addWidget(confirmation_note)
        self.show_success_dialogs_checkbox = QCheckBox(
            "Show success information dialogs"
        )
        self.show_success_dialogs_checkbox.setChecked(show_success_dialogs)
        behavior_layout.addWidget(self.show_success_dialogs_checkbox)
        success_note = QLabel(
            "Errors and warnings are always shown."
        )
        success_note.setWordWrap(True)
        behavior_layout.addWidget(success_note)
        behavior_layout.addStretch(1)
        self.tabs.addTab(behavior_tab, "Behavior")
        layout.addWidget(self.tabs)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        layout.addWidget(self.button_box)
        self._update_ok_button()

    @property
    def visible_columns(self) -> set[int]:
        return {
            column
            for column, checkbox in self.column_checkboxes.items()
            if checkbox.isChecked()
        }

    @property
    def acoustid_client_key(self) -> str:
        return self.acoustid_client_key_input.text().strip()

    @property
    def acoustid_user_key(self) -> str:
        return self.acoustid_user_key_input.text().strip()

    @property
    def fpcalc_path(self) -> str:
        return self.fpcalc_path_input.text().strip()

    @property
    def protected_terms(self) -> list[str]:
        terms: list[str] = []
        seen: set[str] = set()
        for line in self.protected_terms_input.toPlainText().splitlines():
            term = line.strip()
            folded = term.casefold()
            if term and folded not in seen:
                terms.append(term)
                seen.add(folded)
        return terms

    @property
    def advance_after_save(self) -> bool:
        return self.advance_after_save_checkbox.isChecked()

    @property
    def show_confirmations(self) -> bool:
        return self.show_confirmations_checkbox.isChecked()

    @property
    def show_success_dialogs(self) -> bool:
        return self.show_success_dialogs_checkbox.isChecked()

    def _show_all_columns(self) -> None:
        for checkbox in self.column_checkboxes.values():
            checkbox.setChecked(True)

    def _browse_fpcalc(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Select fpcalc.exe",
            self.fpcalc_path_input.text(),
            "fpcalc.exe (fpcalc.exe);;Executable files (*.exe)",
        )
        if path:
            self.fpcalc_path_input.setText(path)

    def _update_ok_button(self) -> None:
        ok_button = self.button_box.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button is not None:
            ok_button.setEnabled(
                any(box.isChecked() for box in self.column_checkboxes.values())
            )
