"""Makes docs/demo/iptv-player-demo.mp4: a 20 s first run (title card, the sign-in dialog typed into, Live TV, a channel playing).

    python tools/demo/make_demo.py

Needs build/iptv_bench.exe, deps (Qt, libmpv) and ffmpeg with libx264 on PATH. Nothing shows on screen and nothing is heard: the dialog
part runs offscreen, the window part is clipped to one pixel at opacity 0, and the sample stream has no sound. The app signs in to a
made-up address (http://my-provider.example:8080) with made-up details; HTTP_PROXY sends every request to demo_provider.py here.
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CPP = os.path.dirname(os.path.dirname(HERE))
QT_BIN = os.path.join(CPP, "deps", "qt", "6.11.1", "msvc2022_64", "bin")
BENCH = os.path.join(CPP, "build", "iptv_bench.exe")
FONTS = os.path.join(CPP, "assets", "fonts")
OUT = os.path.join(os.path.dirname(CPP), "docs", "demo", "iptv-player-demo.mp4")


def ff(*args, cwd):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], cwd=cwd, check=True)


def record(which, work, media):
    provider = subprocess.Popen([sys.executable, os.path.join(HERE, "demo_provider.py"), os.path.join(CPP, "tests", "compat")],
                                stdout=subprocess.PIPE, text=True, env=dict(os.environ, IPTV_MEDIA_DIR=media))
    port = provider.stdout.readline().split()[1]
    home = tempfile.mkdtemp(prefix="iptv_demo_home_")
    try:
        proxy = f"http://127.0.0.1:{port}"
        env = dict(os.environ, APPDATA=home, LOCALAPPDATA=home, HTTP_PROXY=proxy, HTTPS_PROXY=proxy, NO_PROXY="",
                   IPTV_ASSETS_DIR=os.path.join(CPP, "assets"),
                   PATH=os.pathsep.join([os.path.join(CPP, "deps", "libmpv"), QT_BIN, os.environ["PATH"]]))
        env.pop("IPTV_PERF_HIDDEN", None)  # the dialog must show (offscreen) and accept a made-up host; the bench hides itself
        subprocess.run([BENCH, "demo", which, os.path.join(work, which + ".mp4"), "http://my-provider.example:8080", "demo_user", "hunter22"],
                       cwd=CPP, env=env, timeout=180, check=True)
    finally:
        provider.terminate()
        shutil.rmtree(home, ignore_errors=True)


def main():
    work = tempfile.mkdtemp(prefix="iptv_demo_")
    try:
        media = os.path.join(work, "media")
        os.makedirs(media)
        shutil.copy(os.path.join(FONTS, "BricolageGrotesque.ttf"), os.path.join(work, "font.ttf"))
        shutil.copy(os.path.join(FONTS, "HankenGrotesk-Bold.ttf"), os.path.join(work, "hb.ttf"))
        # The sample channel: the design's colours drifting, no sound, 20 s (the stand-in loops it).
        ff("-f", "lavfi", "-i", "gradients=s=1920x1080:r=25:n=4:c0=0xff6a2b:c1=0x2c5bff:c2=0x7a1fa2:c3=0x0b1030:speed=0.02:type=radial:d=20",
           "-vf", "drawtext=fontfile=hb.ttf:text='Sample stream':fontcolor=white@0.92:fontsize=120:x=(w-tw)/2:y=(h-th)/2-40,"
                  "drawtext=fontfile=hb.ttf:text='Your channels play here':fontcolor=white@0.7:fontsize=48:x=(w-tw)/2:y=(h/2)+70",
           "-t", "20", "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-b:v", "6M", "-maxrate", "6M", "-bufsize", "12M",
           "-g", "50", "-keyint_min", "50", "-sc_threshold", "0", "-an", "-f", "mpegts", os.path.join("media", "test1080_h264.ts"), cwd=work)
        record("signin", work, media)
        record("app", work, media)
        ff("-ss", "0.05", "-i", "signin.mp4", "-frames:v", "1", "room.png", cwd=work)
        cap = "fontfile=hb.ttf:fontcolor=white:fontsize=36:box=1:boxcolor=black@0.6:boxborderw=22:x=(w-tw)/2:y=h-th-70"
        graph = (
            "[0:v]format=yuv420p,"
            "drawtext=fontfile=font.ttf:text='IPTV Player':fontcolor=white:fontsize=150:x=(w-tw)/2:y=(h/2)-190,"
            "drawtext=fontfile=hb.ttf:text='Live TV for Windows, up to 4K':fontcolor=white@0.75:fontsize=44:x=(w-tw)/2:y=(h/2)+5,"
            "drawtext=fontfile=hb.ttf:text='Download IPTVPlayer-Setup-3.0.0.exe from GitHub Releases, then run it':fontcolor=white:fontsize=34:"
            "box=1:boxcolor=white@0.12:boxborderw=24:x=(w-tw)/2:y=(h/2)+130,"
            "fade=t=in:st=0:d=0.4,settb=1/30,fps=30[a];"
            f"[1:v]format=yuv420p,setpts=PTS-STARTPTS,drawtext={cap}:text='1   Enter the details your IPTV provider gave you':enable='lt(t,6.9)',"
            f"drawtext={cap}:text='Signing in...':enable='gte(t,6.9)',settb=1/30,fps=30[b];"
            f"[2:v]format=yuv420p,setpts=PTS-STARTPTS,drawtext={cap}:text='2   Open Live TV and pick a channel':enable='lt(t,4.3)',"
            f"drawtext={cap}:text='3   Watch':enable='between(t,4.3,7.6)',"
            f"drawtext={cap}:text='Free download on the GitHub Releases page':enable='gte(t,7.6)',"
            "fade=t=out:st=9.7:d=0.5,settb=1/30,fps=30[c];"
            "[a][b]xfade=transition=fade:duration=0.4:offset=2.0[ab];"
            "[ab][c]xfade=transition=fade:duration=0.4:offset=9.8,format=yuv420p[v]")
        ff("-loop", "1", "-t", "2.4", "-framerate", "30", "-i", "room.png", "-ss", "0.2", "-t", "8.2", "-i", "signin.mp4",
           "-ss", "0.3", "-t", "10.2", "-i", "app.mp4", "-filter_complex", graph, "-map", "[v]", "-c:v", "libx264", "-preset", "slow",
           "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-r", "30", "demo.mp4", cwd=work)
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        shutil.copy(os.path.join(work, "demo.mp4"), OUT)
        print("wrote", OUT)
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
