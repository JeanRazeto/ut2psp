# Install Undertale on a PSP

You need a Mac, Steam Undertale v1.08 and a PSP-3000 running ARK. It is tested on Intel Macs. On
Apple Silicon it should build the game, but that is untested, and the menu preview, whose helper
programs are Intel-only, may be skipped.
The UT2PSP download includes the PSP runtime, preprocessor and menu-preview tools. If a copy is
missing, UT2PSP downloads it from Game Jolt on your first build (about 32 MB).
Allow about 175 MB free on the Memory Stick. For a USB update, leave room for a backup of your
existing install as well.

## Build on your Mac

1. Install **Python 3.14** from <https://www.python.org/downloads/macos/> (once). Other versions
   don't work.
2. Unzip UT2PSP and double-click **Start.command**. If macOS says it can't be opened because it is
   from an unidentified developer, right-click it, choose **Open**, then **Open** again (or use
   **System Settings → Privacy & Security → Open Anyway**). The first run downloads a few Python
   packages and needs an internet connection. The controls then open in your browser. Leave the
   Terminal window open while you use it.
3. If UT2PSP can't find Undertale, give it the path to `UNDERTALE.app`.
4. Choose where to save the `UNDERTALE` folder and click **Build PSP folder**. The build takes a
   few minutes.

If you see **PSP preprocessor not detected**, quit UT2PSP, unzip a fresh copy in **Downloads**, and
open **Start.command** from inside the new folder.

## Copy to the PSP

1. On the PSP, open **Settings → USB Connection**, then click **Install to PSP** in UT2PSP. To copy
   by hand, put the `UNDERTALE` folder inside `PSP/GAME`.
2. Eject the Memory Stick. On the PSP, open ARK's **Custom Firmware Settings**, select **Use Extra
   Memory** and choose **Force MAX** (called **Forced** in some versions). If you can't find the
   setting, look in ARK's Recovery Menu.
3. Highlight the game in the menu. After a moment the intro preview plays with a six-second clip.
   Press Cross to start the game and give it a few seconds.

A black screen for a few seconds at launch is normal. If the game sends you back to the PSP menu,
check **Use Extra Memory** again; **Force MAX** fixed that startup failure on the PSP-3000 used for
testing.

## Updating and saves

Build into a new folder and click **Install to PSP**. UT2PSP keeps your saves and backs up the
previous install under `PSP/UT2PSP-backup-…`. If you copy files by hand, back up your existing
`UNDERTALE` folder first: the game saves to that folder.

## Controls

D-pad moves; in battles the analog nub works too. Cross confirms, Circle cancels, Triangle opens
the menu. You can swap Cross and Circle in UT2PSP before building. Holding Select can quit the
game.
