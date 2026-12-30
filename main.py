from gui import ChatApp, _apply_theme_at_runtime


def main():
    _apply_theme_at_runtime()   # палитра из otter_theme.py → константы gui
    app = ChatApp()
    app.mainloop()


if __name__ == "__main__":
    main()
