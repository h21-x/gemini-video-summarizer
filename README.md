# Gemini Video Summarizer

A free, open-source app for **Windows, macOS and Linux** that turns videos (YouTube, Instagram or your own files) into written summaries, using your own Google Gemini API key.

**[Web page](https://h21-x.github.io/gemini-video-summarizer/)** · Download: [Windows](https://github.com/h21-x/gemini-video-summarizer/releases/latest/download/GeminiVideoSummarizer-portable.zip) · [Mac, Apple chip](https://github.com/h21-x/gemini-video-summarizer/releases/latest/download/GeminiVideoSummarizer-macos-apple-silicon.zip) · [Mac, Intel](https://github.com/h21-x/gemini-video-summarizer/releases/latest/download/GeminiVideoSummarizer-macos-intel.zip) · [Linux](https://github.com/h21-x/gemini-video-summarizer/releases/latest/download/GeminiVideoSummarizer-linux.tar.gz) · [Small Windows setup](https://github.com/h21-x/gemini-video-summarizer/releases/latest/download/GeminiVideoSummarizer-setup.zip)

From source on macOS or Linux: `bash run.sh`

![The app window](docs/soft.png)

- Saves notes as Markdown (the default), web page, PDF, Word or text; tick any number and keep them with Settings > Save as my default. The web page has Share, Save as PDF and Copy buttons.
- Standard, Quick Notes, Full Lesson or Auto, for the whole queue or single videos.
- Checks every set of notes against the video and adds what was missed.
- **Long videos are split automatically.** Cuts fall at chapter marks or natural pauses in the speech, never mid-sentence. The parts are read at the same time, then merged into one set of notes. Local files use the same pause detection.
- **Whole playlists and channels.** Paste a playlist link and every video is queued. Notes go into one folder per channel and playlist, numbered in the playlist's own order (`01_`, `02_`, ...).
- Picks the style and the note structure from what the video contains: trading, cooking, engineering, film and more. Optional web research adds sources.
- Several API keys share the load: when one reaches its limit the next takes over, and slower models are skipped. A stopped run resumes where it left off.
- Members-only and unlisted videos work too (browser login, download and upload).
- Instagram posts that need a sign-in: sign in once in Firefox when the app opens the page, and the run carries on.

Unzip, run, click **API keys...**, paste a link, click **Start Queue**. Details: [README_V2.txt](README_V2.txt).

Videos are sent to Google's Gemini service under your own key.

Licence: [MIT](LICENSE).
