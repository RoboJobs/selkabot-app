"""The customer screen: a full-screen Tk window on the 1280x800 touch screen.

It only draws `state.Kiosk` and turns taps into events for the controller.
Checkbox ticks, the keypad digits and the contact text are local until the
customer confirms them. Everything is touch-driven: no system keyboard.
"""

from __future__ import annotations

import logging
import tkinter as tk
import tkinter.font as tkfont
from collections.abc import Callable
from typing import Any

from PIL import Image, ImageDraw, ImageTk

from sw.kiosk import questions as q
from sw.kiosk import state as st
from sw.kiosk.strings import CONSENT_KEYS, TERMS, required_accepted, text

logger = logging.getLogger(__name__)

FONT_CANDIDATES = (
    "NanumSquareRound",
    "NanumSquare",
    "NanumBarunGothic",
    "NanumGothic",
    "Noto Sans CJK KR",
    "Noto Sans CJK HK",
)
BG = "#ffffff"
FG = "#1d1d1f"
MUTED = "#6e6e73"
ACCENT = "#ff5a36"
ACCENT_DARK = "#d9431f"
LIGHT = "#f2f2f5"
DISABLED = "#c7c7cc"
WRAP = 1120
KEY_ROWS = ("1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm")
KEY_EXTRA = ("@", ".", "_", "-", ".com")

Send = Callable[[st.Ev, Any], None]


def _box_images(master: tk.Misc, size: int = 44) -> tuple[Any, Any]:
    """Big (touch-sized) unchecked and checked box images for Checkbuttons."""
    images = []
    for checked in (False, True):
        image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        box = (2, 2, size - 3, size - 3)
        if checked:
            draw.rounded_rectangle(box, radius=8, fill=ACCENT)
            w = size // 10
            draw.line(
                [(size * 0.24, size * 0.52), (size * 0.43, size * 0.70),
                 (size * 0.77, size * 0.30)],
                fill="white", width=w, joint="curve",
            )  # fmt: skip
        else:
            draw.rounded_rectangle(box, radius=8, fill="white", outline=MUTED, width=3)
        images.append(ImageTk.PhotoImage(image, master=master))
    return images[0], images[1]


def pick_font_family(root: tk.Misc) -> str:
    available = set(tkfont.families(root))
    for family in FONT_CANDIDATES:
        if family in available:
            return family
    return "TkDefaultFont"


class KioskWindow:
    def __init__(
        self,
        master: tk.Misc,
        send: Send,
        touched: Callable[[], None],
        geometry: str,
        fullscreen: bool,
    ) -> None:
        self._send = send
        self.window = tk.Toplevel(master, bg=BG)
        self.window.title("Selkabot")
        self.window.protocol("WM_DELETE_WINDOW", lambda: None)  # operator closes app
        self.window.geometry(geometry)
        if fullscreen:
            # No title bar, exactly on the configured monitor.
            self.window.overrideredirect(True)
        self.window.bind("<ButtonPress>", lambda _e: touched(), add="+")
        family = pick_font_family(self.window)
        self.f_huge = (family, 40, "bold")
        self.f_title = (family, 30, "bold")
        self.f_button = (family, 26, "bold")
        self.f_body = (family, 20)
        self.f_small = (family, 16)
        self.f_item = (family, 19, "bold")
        self._body: tk.Frame | None = None
        self._key: tuple[Any, ...] | None = None
        self._qr_image: Any = None
        # Local input, reset whenever a new screen is drawn.
        self._ticks: dict[str, tk.BooleanVar] = {}
        self._digits = ""
        self._contact_kind = q.EMAIL
        self._contact_text = ""
        self._contact_consent = tk.BooleanVar(master=self.window, value=False)
        self._keep_terms_for: str | None = None
        self._box_off, self._box_on = _box_images(self.window)

    def destroy(self) -> None:
        self.window.destroy()

    # Drawing -----------------------------------------------------------------

    def render(self, k: st.Kiosk) -> None:
        session = k.session.id if k.session else None
        key = (k.screen, k.lang, k.question, session)
        if key == self._key:
            return
        self._key = key
        if self._body is not None:
            self._body.destroy()
        self._body = tk.Frame(self.window, bg=BG)
        self._body.pack(fill="both", expand=True)
        self._header(k)
        draw = {
            st.Screen.WELCOME: self._welcome,
            st.Screen.RECORDING: self._recording,
            st.Screen.TERMS: self._terms,
            st.Screen.DECLINED: self._declined,
            st.Screen.SURVEY: self._survey,
            st.Screen.CONTACT: self._contact,
            st.Screen.WAIT: self._wait,
            st.Screen.QR: self._qr,
            st.Screen.NO_VIDEO: self._no_video,
            st.Screen.THANKS: self._thanks,
        }[k.screen]
        draw(k)

    def _header(self, k: st.Kiosk) -> None:
        bar = tk.Frame(self._body, bg=BG)
        bar.pack(fill="x", padx=24, pady=(16, 0))
        if k.screen is st.Screen.SURVEY:
            total = len(q.CHOICE_QUESTIONS) + 1
            tk.Label(
                bar, text=f"{k.question + 1} / {total}", font=self.f_body,
                fg=MUTED, bg=BG,
            ).pack(side="left")  # fmt: skip
        elif k.screen is st.Screen.CONTACT:
            total = len(q.CHOICE_QUESTIONS) + 1
            tk.Label(
                bar, text=f"{total} / {total}", font=self.f_body, fg=MUTED, bg=BG
            ).pack(side="left")
        other = "en" if k.lang == "ko" else "ko"
        self._button(
            bar, text("language_button", k.lang),
            lambda: self._send(st.Ev.LANGUAGE, other),
            small=True, light=True,
        ).pack(side="right")  # fmt: skip

    def _button(
        self,
        parent: tk.Misc,
        label: str,
        command: Callable[[], None],
        *,
        small: bool = False,
        light: bool = False,
        width: int | None = None,
    ) -> tk.Button:
        bg, fg, active = (
            (LIGHT, FG, DISABLED) if light else (ACCENT, "white", ACCENT_DARK)
        )
        button = tk.Button(
            parent,
            text=label,
            command=command,
            font=self.f_small if small else self.f_button,
            bg=bg,
            fg=fg,
            activebackground=active,
            activeforeground=fg,
            disabledforeground="white",
            relief="flat",
            bd=0,
            highlightthickness=0,
            padx=20 if small else 28,
            pady=8 if small else 18,
            cursor="hand2",
        )
        if width is not None:
            button.config(width=width)
        return button

    def _centered(self, title: str, sub: str = "") -> tk.Frame:
        box = tk.Frame(self._body, bg=BG)
        box.place(relx=0.5, rely=0.45, anchor="center")
        tk.Label(
            box, text=title, font=self.f_huge, fg=FG, bg=BG, wraplength=WRAP,
            justify="center",
        ).pack(pady=(0, 16))  # fmt: skip
        if sub:
            tk.Label(
                box, text=sub, font=self.f_body, fg=MUTED, bg=BG, wraplength=WRAP,
                justify="center",
            ).pack()  # fmt: skip
        return box

    def _welcome(self, k: st.Kiosk) -> None:
        self._centered(text("welcome_title", k.lang), text("welcome_sub", k.lang))

    def _recording(self, k: st.Kiosk) -> None:
        box = self._centered(
            text("recording_title", k.lang), text("recording_sub", k.lang)
        )
        tk.Label(box, text="●  REC", font=self.f_title, fg=ACCENT, bg=BG).pack(
            pady=(24, 0)
        )

    def _wait(self, k: st.Kiosk) -> None:
        self._centered(text("wait_title", k.lang), text("wait_sub", k.lang))

    def _no_video(self, k: st.Kiosk) -> None:
        self._centered(text("no_video_title", k.lang), text("no_video_sub", k.lang))

    def _thanks(self, k: st.Kiosk) -> None:
        self._centered(text("thanks_title", k.lang), text("thanks_sub", k.lang))

    # Terms -------------------------------------------------------------------

    def _terms(self, k: st.Kiosk) -> None:
        session = k.session.id if k.session else None
        if self._keep_terms_for != session:
            # A new customer: nothing ticked. A language switch keeps the ticks.
            self._ticks = {
                key: tk.BooleanVar(master=self.window, value=False)
                for key in CONSENT_KEYS
            }
            self._keep_terms_for = session
        lang = k.lang
        tk.Label(
            self._body, text=text("terms_title", lang), font=self.f_title, fg=FG,
            bg=BG,
        ).pack(anchor="w", padx=40, pady=(4, 0))  # fmt: skip
        tk.Label(
            self._body,
            text=f"{text('terms_company', lang)}\n{text('terms_intro', lang)}",
            font=self.f_small, fg=MUTED, bg=BG, justify="left",
        ).pack(anchor="w", padx=40)  # fmt: skip

        footer = tk.Frame(self._body, bg=BG)
        footer.pack(side="bottom", fill="x", padx=40, pady=16)
        scroller = _TouchScroll(self._body)
        scroller.pack(fill="both", expand=True, padx=40, pady=8)
        inner = scroller.inner

        continue_button = self._button(
            footer, text("agree_continue", lang), lambda: self._accept()
        )

        def refresh() -> None:
            ok = required_accepted({key: v.get() for key, v in self._ticks.items()})
            continue_button.config(
                state="normal" if ok else "disabled", bg=ACCENT if ok else DISABLED
            )

        for item in TERMS:
            row = tk.Frame(inner, bg=LIGHT, padx=16, pady=12)
            row.pack(fill="x", pady=6)
            head = tk.Frame(row, bg=LIGHT)
            head.pack(fill="x")
            if item.key is not None:
                var = self._ticks[item.key]
                tag = text("required" if item.required else "optional", lang)
                check = tk.Checkbutton(
                    head,
                    text=f"{tag} {item.title[lang]}",
                    variable=var,
                    command=refresh,
                    font=self.f_item,
                    bg=LIGHT,
                    fg=ACCENT if item.required else FG,
                    activebackground=LIGHT,
                    image=self._box_off,
                    selectimage=self._box_on,
                    compound="left",
                    indicatoron=False,
                    selectcolor=LIGHT,
                    relief="flat",
                    offrelief="flat",
                    overrelief="flat",
                    anchor="w",
                    justify="left",
                    wraplength=800,
                    padx=4,
                    pady=6,
                    bd=0,
                    highlightthickness=0,
                )
                check.pack(side="left", fill="x", expand=True)
            else:
                tk.Label(
                    head, text=item.title[lang], font=self.f_item, fg=FG, bg=LIGHT,
                    anchor="w",
                ).pack(side="left", fill="x", expand=True)  # fmt: skip
            details = tk.Label(
                row,
                text="\n".join(f"• {line}" for line in item.details[lang]),
                font=self.f_small, fg=FG, bg=LIGHT, justify="left", anchor="w",
                wraplength=1060,
            )  # fmt: skip
            toggle = self._button(
                head, text("details_show", lang), lambda: None, small=True, light=True
            )
            toggle.config(bg="white")

            def flip(d=details, t=toggle) -> None:
                if d.winfo_ismapped():
                    d.pack_forget()
                    t.config(text=text("details_show", lang))
                else:
                    d.pack(fill="x", pady=(8, 0))
                    t.config(text=text("details_hide", lang))
                scroller.update_region()

            toggle.config(command=flip)
            toggle.pack(side="right")
        scroller.bind_drag()

        def agree_all() -> None:
            for var in self._ticks.values():
                var.set(True)
            refresh()

        self._button(footer, text("agree_all", lang), agree_all, light=True).pack(
            side="left"
        )
        self._button(
            footer, text("decline", lang), lambda: self._decline(), light=True
        ).pack(side="left", padx=16)
        continue_button.pack(side="right")
        refresh()

    def _consent_values(self) -> dict[str, bool]:
        return {key: var.get() for key, var in self._ticks.items()}

    def _accept(self) -> None:
        self._send(st.Ev.TERMS_ACCEPT, self._consent_values())

    def _decline(self) -> None:
        self._send(st.Ev.TERMS_DECLINE, self._consent_values())

    def _declined(self, k: st.Kiosk) -> None:
        box = self._centered(
            text("declined_title", k.lang), text("declined_sub", k.lang)
        )
        row = tk.Frame(box, bg=BG)
        row.pack(pady=(40, 0))
        self._button(
            row, text("declined_back", k.lang),
            lambda: self._send(st.Ev.DECLINED_BACK, None), light=True,
        ).pack(side="left", padx=12)  # fmt: skip
        self._button(
            row, text("declined_survey", k.lang),
            lambda: self._send(st.Ev.DECLINED_SURVEY, None),
        ).pack(side="left", padx=12)  # fmt: skip

    # Survey ------------------------------------------------------------------

    def _survey(self, k: st.Kiosk) -> None:
        question = q.CHOICE_QUESTIONS[k.question]
        lang = k.lang
        self._digits = ""
        tk.Label(
            self._body, text=question.title[lang], font=self.f_huge, fg=FG, bg=BG,
            wraplength=WRAP, justify="center",
        ).pack(pady=(36, 28))  # fmt: skip
        area = tk.Frame(self._body, bg=BG)
        area.pack(fill="both", expand=True, padx=80)
        self._options(area, question, lang)
        self._survey_footer(lang, back=k.question > 0, skip=True)

    def _options(self, area: tk.Frame, question: q.Question, lang: str) -> None:
        for child in area.winfo_children():
            child.destroy()
        columns = 2 if len(question.options) <= 4 else 3
        for i, option in enumerate(question.options):
            if option.keypad:
                command = lambda o=option: self._keypad(area, question, o, lang)  # noqa: E731
            else:
                command = lambda o=option: self._send(  # noqa: E731
                    st.Ev.ANSWER, (o.value, dict(o.extra))
                )
            button = self._button(area, option.label[lang], command)
            button.grid(
                row=i // columns, column=i % columns, sticky="nsew", padx=12, pady=12
            )
        for c in range(columns):
            area.columnconfigure(c, weight=1, uniform="opt")

    def _keypad(
        self, area: tk.Frame, question: q.Question, option: q.Option, lang: str
    ) -> None:
        for child in area.winfo_children():
            child.destroy()
        for c in range(4):
            area.columnconfigure(c, weight=0, uniform="")
        self._digits = ""
        unit = text("keypad_unit", lang)
        shown = tk.Label(
            area, text=f"_ {unit}", font=self.f_huge, fg=FG, bg=LIGHT, width=14
        )
        shown.pack(pady=(0, 12))
        pad = tk.Frame(area, bg=BG)
        pad.pack()
        ok_button = self._button(pad, text("keypad_ok", lang), lambda: None, width=5)

        def update() -> None:
            amount = q.keypad_amount(self._digits)
            shown.config(text=f"{amount:,} {unit}" if amount else f"_ {unit}")
            ok_button.config(
                state="normal" if amount else "disabled",
                bg=ACCENT if amount else DISABLED,
            )

        def press(key: str) -> None:
            if key == "⌫":
                self._digits = self._digits[:-1]
            else:
                self._digits = (self._digits + key)[: q.KEYPAD_MAX_DIGITS]
            update()

        def confirm() -> None:
            amount = q.keypad_amount(self._digits)
            if amount:
                self._send(st.Ev.ANSWER, (amount, dict(option.extra)))

        ok_button.config(command=confirm)
        keys = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "⌫", "0", "000"]
        for i, key in enumerate(keys):
            self._button(pad, key, lambda x=key: press(x), light=True, width=4).grid(
                row=i // 3, column=i % 3, padx=6, pady=6
            )
        ok_button.grid(row=0, column=3, rowspan=4, sticky="ns", padx=(18, 0), pady=6)
        cancel = self._button(
            area, "✕", lambda: self._options(area, question, lang), small=True,
            light=True,
        )  # fmt: skip
        cancel.place(relx=1.0, rely=0.0, anchor="ne")
        update()

    def _survey_footer(self, lang: str, *, back: bool, skip: bool) -> tk.Frame:
        footer = tk.Frame(self._body, bg=BG)
        footer.pack(side="bottom", fill="x", padx=40, pady=20)
        if back:
            self._button(
                footer, text("back", lang), lambda: self._send(st.Ev.BACK, None),
                small=True, light=True,
            ).pack(side="left")  # fmt: skip
        if skip:
            self._button(
                footer, text("skip", lang), lambda: self._send(st.Ev.SKIP, None),
                small=True, light=True,
            ).pack(side="right")  # fmt: skip
        return footer

    # Contact -----------------------------------------------------------------

    def _contact(self, k: st.Kiosk) -> None:
        lang = k.lang
        session = k.session
        consent_given = bool(session and session.contact_consent)
        self._contact_text = ""
        self._contact_kind = q.EMAIL
        self._contact_consent.set(consent_given)
        title = next(x for x in q.QUESTIONS if x.kind == q.CONTACT).title[lang]
        tk.Label(
            self._body, text=title, font=self.f_title, fg=FG, bg=BG,
            wraplength=WRAP, justify="center",
        ).pack(pady=(4, 8))  # fmt: skip

        kinds = tk.Frame(self._body, bg=BG)
        kinds.pack()
        shown = tk.Label(
            self._body, text="", font=self.f_title, fg=FG, bg=LIGHT, width=34,
            anchor="w", padx=16, pady=6,
        )  # fmt: skip
        shown.pack(pady=8)
        footer = tk.Frame(self._body, bg=BG)
        footer.pack(side="bottom", fill="x", padx=40, pady=(4, 14))
        save = self._button(footer, text("contact_save", lang), lambda: None)
        kind_buttons: dict[str, tk.Button] = {}

        def update() -> None:
            prefix = "@" if self._contact_kind == q.INSTAGRAM else ""
            shown.config(text=f"{prefix}{self._contact_text}▏")
            ok = self._contact_consent.get() and q.contact_valid(
                self._contact_kind, self._contact_text
            )
            save.config(state="normal" if ok else "disabled",
                        bg=ACCENT if ok else DISABLED)  # fmt: skip
            for name, button in kind_buttons.items():
                active = name == self._contact_kind
                button.config(bg=ACCENT if active else LIGHT,
                              fg="white" if active else FG)  # fmt: skip

        def choose(kind: str) -> None:
            self._contact_kind = kind
            update()

        for kind, label in (
            (q.EMAIL, "contact_email"),
            (q.INSTAGRAM, "contact_instagram"),
        ):
            kind_buttons[kind] = self._button(
                kinds, text(label, lang), lambda x=kind: choose(x), small=True
            )
            kind_buttons[kind].pack(side="left", padx=8)

        def press(key: str) -> None:
            if key == "⌫":
                self._contact_text = self._contact_text[:-1]
            elif len(self._contact_text) < 60:
                self._contact_text += key
            update()

        board = tk.Frame(self._body, bg=BG)
        board.pack(pady=2)
        for r, row in enumerate((*KEY_ROWS, (*KEY_EXTRA, "⌫"))):
            line = tk.Frame(board, bg=BG)
            line.pack(pady=2)
            for key in row:
                button = self._button(
                    line, key, lambda x=key: press(x), small=True, light=True,
                    width=5 if len(key) > 1 else 3,
                )  # fmt: skip
                button.config(font=self.f_body, pady=6)
                button.pack(side="left", padx=3)

        if not consent_given:
            tk.Checkbutton(
                self._body, text=text("contact_consent", lang),
                variable=self._contact_consent, command=update, font=self.f_small,
                bg=BG, fg=FG, activebackground=BG, selectcolor=BG,
                image=self._box_off, selectimage=self._box_on, compound="left",
                indicatoron=False, relief="flat", offrelief="flat",
                overrelief="flat", wraplength=1050, justify="left", bd=0,
                highlightthickness=0, padx=6,
            ).pack(pady=(6, 0))  # fmt: skip

        def submit() -> None:
            self._send(
                st.Ev.CONTACT_SAVE,
                (self._contact_kind, self._contact_text, self._contact_consent.get()),
            )

        save.config(command=submit)
        self._button(
            footer, text("back", lang), lambda: self._send(st.Ev.BACK, None),
            small=True, light=True,
        ).pack(side="left")  # fmt: skip
        save.pack(side="right")
        self._button(
            footer, text("skip", lang), lambda: self._send(st.Ev.CONTACT_SKIP, None),
            light=True,
        ).pack(side="right", padx=16)  # fmt: skip
        update()

    # QR ----------------------------------------------------------------------

    def _qr(self, k: st.Kiosk) -> None:
        video = k.session.video if k.session and k.session.video else k.last_video
        lang = k.lang
        tk.Label(
            self._body, text=text("qr_title", lang), font=self.f_title, fg=FG, bg=BG,
        ).pack(pady=(4, 8))  # fmt: skip
        if video is not None:
            try:
                image = Image.open(video.qr).convert("RGB")
                image = image.resize((460, 460), Image.Resampling.NEAREST)
                self._qr_image = ImageTk.PhotoImage(image, master=self.window)
                tk.Label(self._body, image=self._qr_image, bg=BG).pack()
            except OSError:
                logger.exception("QR image %s could not be shown", video.qr)
                tk.Label(
                    self._body, text=video.url, font=self.f_body, bg=BG,
                    wraplength=WRAP,
                ).pack(pady=40)  # fmt: skip
        tk.Label(
            self._body, text=text("qr_sub", lang), font=self.f_body, fg=MUTED, bg=BG,
            wraplength=WRAP,
        ).pack(pady=(8, 0))  # fmt: skip
        self._button(
            self._body, text("qr_done", lang),
            lambda: self._send(st.Ev.QR_DONE, None), width=10,
        ).pack(pady=12)  # fmt: skip


class _TouchScroll(tk.Frame):
    """A vertically scrolling frame that follows a finger drag or the wheel."""

    def __init__(self, master: tk.Misc) -> None:
        super().__init__(master, bg=BG)
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0, bd=0)
        bar = tk.Scrollbar(self, orient="vertical", command=self.canvas.yview,
                           width=28)  # fmt: skip
        self.canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg=BG)
        self._item = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda _e: self.update_region())
        self.canvas.bind(
            "<Configure>",
            lambda e: self.canvas.itemconfigure(self._item, width=e.width),
        )
        self._last_y = 0

    def update_region(self) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def bind_drag(self) -> None:
        """Drag anywhere on the content (labels and frames) to scroll."""
        widgets = [self.canvas, self.inner]
        stack = list(self.inner.winfo_children())
        while stack:
            widget = stack.pop()
            stack.extend(widget.winfo_children())
            if isinstance(widget, (tk.Frame, tk.Label)):
                widgets.append(widget)
        for widget in widgets:
            widget.bind("<ButtonPress-1>", self._press, add="+")
            widget.bind("<B1-Motion>", self._drag, add="+")
            widget.bind("<Button-4>", lambda _e: self.canvas.yview_scroll(-3, "units"))
            widget.bind("<Button-5>", lambda _e: self.canvas.yview_scroll(3, "units"))

    def _press(self, event: tk.Event) -> None:
        self._last_y = event.y_root

    def _drag(self, event: tk.Event) -> None:
        delta = self._last_y - event.y_root
        self._last_y = event.y_root
        top, bottom = self.canvas.yview()
        height = self.inner.winfo_height() or 1
        if bottom - top < 1:
            self.canvas.yview_moveto(top + delta / height)
