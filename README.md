<p align="center"><img src="docs/icon-256.png" width="128" alt=""></p>

<h1 align="center">Jazz's Clip Finder</h1>

<p align="center">Pulls the most striking 4–6 second shots out of your footage, so you don't have to scrub through it all.</p>

<p align="center"><a href="https://github.com/jazzcallshome/clip-finder/releases/latest"><b>Download for Mac, Windows or Linux</b></a></p>

![Jazz's Clip Finder](docs/screenshot.jpg)

Pick a video, a few videos or a whole folder. Clip Finder watches every second, then saves the best-looking
moments as separate short clips, ready to use. It's made for scenery, B-roll and animation: it only looks
at the picture and ignores dialogue and story.

- **Scores every moment** for colour, contrast, sharpness, detail, exposure and movement.
- **Skips the duds:** black or blank stretches, blurry bits and shaky handheld moments. Smooth pans count in a shot's favour.
- **One continuous shot per clip**, so a clip never ends on a flash of the next scene. For videos that are mostly quick cuts, as animation often is, it lets a clip include a few.
- **No look-alikes:** each clip is compared with the ones already picked and dropped if it looks too similar. The Variety slider sets how strict that is.
- **Fair to every kind of footage:** shots are ranked against the rest of the same video, so dim night scenery and flat-colour animation hold up against bright daylight.
- **Private:** everything runs on your computer. Nothing is uploaded.

Clips are saved as .mp4 files in a "*video name* clips" folder next to each video, or wherever you choose.

## Download

From the [latest release](https://github.com/jazzcallshome/clip-finder/releases/latest):

| Your computer | Download |
|---|---|
| Mac with Apple silicon (M1 and later) | `ClipFinder-Mac-Apple-Silicon.dmg` |
| Mac with an Intel chip | `ClipFinder-Mac-Intel.dmg` |
| Windows 10 or 11 | `ClipFinder-Windows-Setup.exe`, or `ClipFinder-Windows-Portable.zip` to run without installing |
| Linux | `ClipFinder-Linux.AppImage`, or `ClipFinder-Linux.tar.gz` |

Each one carries everything it needs (its own Python, OpenCV and ffmpeg), so there's nothing else to install.

**The first time you open it:**

- **Mac:** open the .dmg and drag the app onto Applications. macOS blocks it the first time because it isn't signed by a registered Apple developer: open System Settings › Privacy & Security and click **Open Anyway** (on macOS 13–14, right-click the app and choose Open). You only do this once.
- **Windows:** if SmartScreen says "Windows protected your PC", click **More info**, then **Run anyway**.
- **Linux:** make the AppImage executable (right-click › Properties › Allow executing, or `chmod +x ClipFinder-Linux.AppImage`), then open it. On Linux it opens in your web browser, and the page has a Quit button.

## Settings

| Setting | What it does |
|---|---|
| Clip length | The range each clip falls in (4–6 seconds by default). |
| Variety | Left gives more clips; right keeps only clips that look clearly different from each other. |
| Most clips per video | Blank means as many as it can find. |
| Quality | High, Medium or Small files. |
| Keep sound | Off by default: clips are silent. |
| Cuts inside a clip | Lets fast-cut videos still produce clips. Otherwise each clip is one continuous shot. |
| Save clips to | Next to each video, or one folder you choose. |

## Building it yourself

The [Build workflow](.github/workflows/build.yml) makes every installer on GitHub's Mac, Windows and Linux machines and tests each one on a generated video. Pushing a tag such as `v1.1` publishes a release.

To build locally:

```bash
ARCH=arm64 ./mac/build.sh      # or ARCH=x86_64; add --install to put it in /Applications
./desktop/build.sh             # on Windows (Git Bash) or Linux
```

To run it straight from the source on any system (opens in your browser):

```bash
python3 -m pip install -r requirements.txt
python3 app.py
```

| File | What it is |
|---|---|
| `engine.py` | Finds and cuts the clips (OpenCV + ffmpeg) |
| `app.py` | The local server, and the Windows/Linux app |
| `ui.html` | The app's page |
| `mac/` | The Mac app (Swift), its icon and build script |
| `desktop/` | Windows and Linux packaging |

## License

Copyright © 2026 Jazz Calls Home.

Jazz's Clip Finder is free software under the [GNU General Public License v3.0](LICENSE): you can use it,
study it, change it and share it, including changed versions, as long as what you share is also under the
GPL with its source code available. It comes with no warranty.

Made by Jazz Calls Home with Claude. The DotGothic16 font is used under the [SIL Open Font License](assets/DotGothic16-OFL.txt).
