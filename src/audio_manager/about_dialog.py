from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from audio_manager import __version__


class AboutDialog(QDialog):
    def __init__(
        self,
        parent: QWidget | None = None,
        show_on_startup: bool = True,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("About SORETAG")
        self.setModal(True)
        self.setMinimumWidth(420)

        layout = QVBoxLayout(self)
        name_label = QLabel("SORETAG")
        name_label.setStyleSheet("font-size: 22px; font-weight: bold;")
        layout.addWidget(name_label)
        layout.addWidget(QLabel("Sora Elong Tagging"))
        layout.addWidget(QLabel(f"Version {__version__}"))
        layout.addSpacing(8)

        description = QLabel(
            "Pengelola koleksi audio ringan untuk Windows. Jelajahi dan putar "
            "audio, edit tag, serta kelola nama dan susunan file."
        )
        description.setWordWrap(True)
        layout.addWidget(description)

        formats = QLabel("Format yang didukung: MP3, M4A, WMA")
        layout.addWidget(formats)

        privacy = QLabel(
            "Katalog disimpan secara lokal. Pencarian metadata MusicBrainz "
            "hanya dilakukan atas permintaan; file audio tidak diunggah."
        )
        privacy.setWordWrap(True)
        layout.addWidget(privacy)

        technologies = QLabel("Dibuat dengan Python, PySide6, Mutagen, dan FFmpeg.")
        technologies.setWordWrap(True)
        layout.addWidget(technologies)

        self.show_on_startup_checkbox = QCheckBox(
            "Tampilkan About setiap kali SORETAG dijalankan"
        )
        self.show_on_startup_checkbox.setChecked(show_on_startup)
        layout.addWidget(self.show_on_startup_checkbox)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)
