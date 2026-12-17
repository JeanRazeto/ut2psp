# Menu-preview tool sources

The Intel Mac download uses two separate executables. Unpack the matching
source archives from this ZIP to rebuild them. FFmpeg 9.0.2 is linked with
x264 at c24e06c2e184345ceb33eb20a15d1024d9fd3497. atracdenc 0.2.3 is at
ec98d6e3fa68565ffd524b869ee7d7918b7d52e7 and includes its libgha submodule
at b4ed00bfd942e476fc9ab95adc0bc77bac407b28.

On an Intel Mac with Xcode Command Line Tools, nasm, pkg-config, and CMake,
run:

```sh
./build_media_macos.sh ./ffmpeg-9.0.2 ./x264 ./atracdenc /path/to/sndfile/headers /path/to/UT2PSP-IntelMac
```

Pass the directory containing `sndfile.h` and the extracted download folder. Run
`Start.command` once first so that `_internal/_soundfile_data` exists there. The helper uses the separate libsndfile library
included with SoundFile. The script writes both executables to `media/bin`.
See the license files inside the corresponding source archives.
