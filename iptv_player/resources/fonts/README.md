# Bundled fonts

Drop the font files here and they load automatically at startup
(`theme._load_fonts()` registers every `.ttf` / `.otf` in this folder).

| Role            | Family          | Used for                                   |
|-----------------|-----------------|--------------------------------------------|
| UI / body       | Hanken Grotesk  | all text except numbers                    |
| Numbers / mono  | JetBrains Mono  | times, durations, channel #, stats, badges |

Recommended files (regular + a heavier weight is enough):

```
HankenGrotesk-Regular.ttf
HankenGrotesk-SemiBold.ttf
HankenGrotesk-Bold.ttf
JetBrainsMono-Regular.ttf
JetBrainsMono-Medium.ttf
```

Both are free/open-source:

- Hanken Grotesk — SIL Open Font License — https://fonts.google.com/specimen/Hanken+Grotesk
- JetBrains Mono — SIL Open Font License — https://www.jetbrains.com/lp/mono/

If this folder is empty the app falls back to **Segoe UI** (body) and
**Consolas** (mono), so it still renders correctly unbundled. Font binaries are
intentionally **not committed** (licensing + repo size); add them locally or in
the build step.
