"""
Windows for the old versions of the game that a version archive has
"""
import tkinter

from tkinter import ttk

from editor import Tooltip
from version_archive import Build, VersionArchive

INSTALLED = "installed"


class VersionWindow:
    """
    Choose the version of the game to open sounds from
    """

    def __init__(self, parent, archive: VersionArchive | None, current: Build | None, choose_folder, callback):
        """
        choose_folder: asks for the folder of an archive, and returns the archive or None
        callback: gets the chosen version, None is the installed game, and the archive that it is in
        """
        self.choose_folder = choose_folder
        self.callback = callback
        self.current = current
        self.root = tkinter.Toplevel(parent)
        self.root.title("Version of the game")
        self.root.transient(parent)
        self.root.minsize(520, 420)
        frame = ttk.Frame(self.root)
        frame.pack(fill="both", expand=True, padx=16, pady=16)
        ttk.Label(frame, wraplength=560, justify="left", text="Open the sounds of an older version of Helldivers 2, to listen to them, save them, "
                  "or bring them into today's game.").pack(anchor="w", pady=(0, 8))
        buttons = ttk.Frame(frame)
        buttons.pack(side="bottom", fill="x", pady=(12, 0))
        self.open_button = ttk.Button(buttons, text="Open", style="Accent.TButton", command=self.choose)
        self.open_button.pack(side="right")
        ttk.Button(buttons, text="Cancel", command=self.root.destroy).pack(side="right", padx=6)
        self.folder_button = ttk.Button(buttons, command=self.change_folder)
        self.folder_button.pack(side="left")
        Tooltip(self.folder_button, "The folder that BuildArchiver makes, with the folders index and chunks in it. It is only read.")
        self.folder_label = ttk.Label(frame, font=("Segoe UI", 9), wraplength=560, justify="left")
        self.folder_label.pack(side="bottom", anchor="w", pady=(6, 0))
        self.list = ttk.Treeview(frame, columns=("title",), height=16, selectmode="browse")
        self.list.heading("#0", text="Date")
        self.list.heading("title", text="Update")
        self.list.column("#0", width=170, stretch=False)
        self.list.column("title", width=380)
        self.list.tag_configure("current", font=("Segoe UI", 10, "bold"))
        scroll_bar = ttk.Scrollbar(frame, orient="vertical", command=self.list.yview)
        self.list.configure(yscrollcommand=scroll_bar.set)
        scroll_bar.pack(side="right", fill="y")
        self.list.pack(side="left", fill="both", expand=True)
        self.list.bind("<Double-Button-1>", lambda event: self.choose() if self.list.identify_row(event.y) else None)
        self.root.bind("<Return>", self.choose)
        self.root.bind("<Escape>", lambda event: self.root.destroy())
        self.show(archive)
        self.list.focus_set()
        self.root.wait_visibility()
        self.root.grab_set()

    def show(self, archive: VersionArchive | None):
        self.archive = archive
        self.list.delete(*self.list.get_children())
        self.list.insert("", "end", iid=INSTALLED, text="Today", values=("The installed game",), tags=("current",) if self.current is None else ())
        for build in archive.builds if archive is not None else ():
            is_current = self.current is not None and build.key == self.current.key
            self.list.insert("", "end", iid=build.key, text=build.name, values=(build.title,), tags=("current",) if is_current else ())
        chosen = self.current.key if self.current is not None and self.list.exists(self.current.key) else INSTALLED
        self.list.selection_set(chosen)
        self.list.focus(chosen)
        self.list.see(chosen)
        self.folder_button.configure(text="Choose the version archive..." if archive is None else "Other folder...")
        self.folder_label.configure(text=f"{len(archive.builds)} versions in {archive.folder}" if archive is not None else
                                    "Old versions come from a version archive on your computer. Choose its folder first.")

    def change_folder(self):
        archive = self.choose_folder(self.root)
        if archive is not None:
            self.show(archive)

    def choose(self, event=None):
        selection = self.list.selection()
        if selection:
            build = self.archive.get_build(selection[0]) if self.archive is not None and selection[0] != INSTALLED else None
            self.root.destroy()
            self.callback(build, self.archive)


class VersionBar:
    """
    Shows that an old version is open
    """

    def __init__(self, parent, on_use, on_back):
        self.frame = tkinter.Frame(parent, background="#6b3f00")
        self.label = tkinter.Label(self.frame, background="#6b3f00", foreground="#ffffff", font=("Segoe UI", 10, "bold"), anchor="w", justify="left")
        self.label.pack(side="left", padx=10, pady=6)
        ttk.Button(self.frame, text="Back to today's game", command=on_back).pack(side="right", padx=(4, 8), pady=4)
        use_button = ttk.Button(self.frame, text="Use in today's game...", style="Accent.TButton", command=on_use)
        use_button.pack(side="right", pady=4)
        Tooltip(use_button, "Makes a mod for today's game out of the sounds that are open")

    def show(self, build: Build, **options):
        title = f" ({build.title})" if build.title else ""
        self.label.configure(text=f"Old version of the game: {build.name}{title}")
        self.frame.pack(**options)

    def hide(self):
        self.frame.pack_forget()


class UseOldSoundsWindow:
    """
    Asks how to bring the old sounds into the installed game
    """

    def __init__(self, parent, build: Build, chosen: list[str], callback):
        """
        chosen: names of the selected events
        callback: gets if it is only for them, with_volumes and silence_new
        """
        self.callback = callback
        self.root = tkinter.Toplevel(parent)
        self.root.title("Use in today's game")
        self.root.resizable(False, False)
        self.root.transient(parent)
        frame = ttk.Frame(self.root)
        frame.pack(padx=16, pady=16)
        ttk.Label(frame, wraplength=460, justify="left", text=f"This opens the same sounds in today's game and makes them like they were on {build.date}. "
                  "Then you can listen to the result, change more, and export it as a mod.").pack(anchor="w", pady=(0, 12))
        self.only_chosen = tkinter.BooleanVar(self.root, bool(chosen))
        ttk.Radiobutton(frame, text="All sounds that are open", variable=self.only_chosen, value=False).pack(anchor="w")
        names = ", ".join(chosen[:2]) + (f" and {len(chosen) - 2} more" if len(chosen) > 2 else "")
        ttk.Radiobutton(frame, text=f"Only for {names}" if chosen else "Only for some events (select them in the list first)", variable=self.only_chosen, value=True,
                        state="normal" if chosen else "disabled").pack(anchor="w", pady=(2, 12))
        self.with_volumes = tkinter.BooleanVar(self.root, True)
        volumes = ttk.Checkbutton(frame, text="Bring back the old volume of every layer too", variable=self.with_volumes)
        volumes.pack(anchor="w")
        Tooltip(volumes, "Often the developers only changed how loud the parts of a sound are, and not the sounds themselves")
        self.silence_new = tkinter.BooleanVar(self.root, False)
        silence = ttk.Checkbutton(frame, text="Silence what was added to these events since then", variable=self.silence_new)
        silence.pack(anchor="w", pady=(2, 0))
        Tooltip(silence, "Otherwise new sounds without an old version play together with the old ones")
        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=(16, 0))
        ttk.Button(buttons, text="Continue", style="Accent.TButton", command=self.confirm).pack(side="right")
        ttk.Button(buttons, text="Cancel", command=self.root.destroy).pack(side="right", padx=6)
        self.root.bind("<Return>", self.confirm)
        self.root.bind("<Escape>", lambda event: self.root.destroy())
        self.root.wait_visibility()
        self.root.grab_set()

    def confirm(self, event=None):
        options = self.only_chosen.get(), self.with_volumes.get(), self.silence_new.get()
        self.root.destroy()
        self.callback(*options)
