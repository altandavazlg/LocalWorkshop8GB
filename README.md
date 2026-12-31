<!-- Assistants working on this project on the author's PC: start with docs/README.md, which is not published. -->
# Local AI Workshop

A Windows program that runs AI models on your own graphics card with **8 GB of video memory**: chat, PDFs,
discussions between several models, pictures and short videos. One setup file installs everything.
Your chats and files stay on your PC.

**[Download the setup file](https://github.com/altandavazlg/LocalWorkshop8GB/releases/latest)**

![A picture made in a chat](pictures/picture.png)

> **Made with AI.** The code, the tests and this page were written by AI assistants, Claude (Anthropic) and Gemini
> (Google, in Antigravity). [altandavazlg](https://github.com/altandavazlg) had the idea, made the decisions and tried the program.
> It was tested on one PC, and the code has had no
> independent review.

## What it does

- **Chat** with several open-weight models and switch between them at any time.
- **Discussion:** two or more models answer your question, criticize each other and write a conclusion.
- **PDFs and scans:** you see the recognized text beside the page and can correct it before a model gets it.
- **Pictures:** describe one, or change an existing one. About 7 seconds, the first one up to 45.
- **Videos:** 2 to 5 seconds, 480p, without sound. 2 seconds take about 2 minutes, 5 seconds about 8.
- **Join videos** with cuts or cross-fades, and shorten clips.
- **Projects** with files that all their chats can use, search in all chats, pinned chats, export to Word and PDF.
- **Updates:** the program tells you about new versions and new models. You decide what is installed.

| Discussion | PDF check | Joining videos |
|---|---|---|
| ![Conclusion of a discussion](pictures/discussion.png) | ![A scanned page beside its text](pictures/pdf.png) | ![Two clips in the join window](pictures/join.png) |

## What you need

- Windows 11, 64-bit
- An NVIDIA graphics card with 8 GB of video memory. Tested with an RTX 5060
- 32 GB of memory
- About 51 GB of downloads for the preselected models. You can choose fewer. Keep some extra space free for unpacking

## Installing

1. Download `LocalWorkshop8GB-Setup.exe` from the [newest release](https://github.com/altandavazlg/LocalWorkshop8GB/releases/latest) and start it.
2. Windows may say that it protected your PC, because the file is not signed. Only continue if you downloaded
   it from this page: "More info", then "Run anyway".
3. Setup checks your PC, uses what is already there (such as Ollama) and lets you choose the models.

To remove it, use "Installed apps" in Windows. Models and chats are only deleted if you tick them.

## Models

They are not part of this repository. Setup downloads them from Ollama and Hugging Face.

| Model | Used for | Download | License |
|---|---|---|---|
| Qwen3.5 9B | Main model, reads scans | 6.6 GB | Apache 2.0 |
| Gemma 4 E4B | Fast answers, critic in discussions | 6.6 GB | Apache 2.0 |
| DeepSeek V4.1-Flash distill 9B | Thinks before it answers | 6.7 GB | Apache 2.0 |
| Qwen3.5 4B (optional) | Names chats, sums up, improves prompts | 3.3 GB | Apache 2.0 |
| FLUX.2 Klein 4B | Pictures | 11.9 GB | Apache 2.0 |
| Wan 2.1 1.3B | Videos | 9.8 GB | Apache 2.0 |
| Abliterated versions of the first three (optional) | Models whose refusals were removed by others | 5.8 to 6.3 GB each | Qwen and Gemma: Apache 2.0. **DeepSeek: none stated** |

The abliterated DeepSeek model is ticked in Setup. Remove the tick if you do not want it. Abliterated models may
write harmful or offensive things that the originals refuse. You are responsible for how you use them.

## Privacy

The models run on your PC, and there is no account. The program goes online to download programs and models, and to
ask GitHub for a newer version. The version check can be switched off in the settings.

## Limits

- Small models make mistakes and invent things. Check anything important.
- Only tested on one PC. If it fails on yours, please [open an issue](https://github.com/altandavazlg/LocalWorkshop8GB/issues).
- Other programs that use the graphics card, such as games or many browser tabs, make it much slower.
- Joined clips do not continue each other: every clip is a new scene.
- PDFs can have up to 300 pages. Models do not see charts and pictures inside them.

## For developers

Python (FastAPI) and React, with a small C# window (WebView2). Ollama runs the chat models, ComfyUI makes pictures and
videos. `workspace/manifest.json` lists all models and versions.

```
cd workspace/ui && npm install && npm run build    # the interface
python build_release.py                            # release/LocalWorkshop8GB-Setup.exe
python -m unittest discover -s tests               # with the Python that Setup installs, or most tests are skipped
```

## Contributors

| Who | What |
|---|---|
| [altandavazlg](https://github.com/altandavazlg) | Idea, decisions, trying the program |
| [Gemini](https://gemini.google.com) in [Google Antigravity](https://antigravity.google) (AI) | Code, reviews, fixes, tests |
| [Claude](https://claude.com/claude-code) in Claude Code (AI) | Code, reviews, fixes, tests |

## License

[MIT](LICENSE) for the code of this project. Models and other programs have their own licenses. Those of the packages
in the interface are in [licenses.txt](workspace/ui/public/licenses.txt).

This project is not connected with Anthropic, Google, NVIDIA or the makers of the models.
