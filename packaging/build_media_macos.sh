#!/bin/sh
# Build the two standalone menu-preview helpers from the release's matching source.
set -eu
if [ "$#" -ne 5 ]; then
    echo "Usage: $0 FFMPEG_SOURCE X264_SOURCE ATRACDENC_SOURCE SNDFILE_INCLUDE APP_DIRECTORY" >&2
    exit 2
fi
ffmpeg_src=$(cd "$1" && pwd)
x264_src=$(cd "$2" && pwd)
atrac_src=$(cd "$3" && pwd)
sndfile_include=$(cd "$4" && pwd)
app=$(cd "$5" && pwd)
sndfile="$app/_internal/_soundfile_data/libsndfile_x86_64.dylib"
test -f "$sndfile"
work=$(mktemp -d "${TMPDIR:-/tmp}/ut2psp-media.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
export MACOSX_DEPLOYMENT_TARGET=12.0
export PATH="/opt/local/bin:$PATH"
jobs=$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 4)
mkdir -p "$work/ffmpeg" "$app/media/bin"
cp -R "$x264_src" "$work/x264"
(
    cd "$work/x264"
    ./configure --prefix="$work/prefix" --enable-static --enable-pic --disable-cli
    make -j "$jobs"
    make install
)
(
    cd "$work/ffmpeg"
    PKG_CONFIG_PATH="$work/prefix/lib/pkgconfig" "$ffmpeg_src/configure" \
        --disable-everything --disable-autodetect --disable-doc --disable-network \
        --disable-ffplay --disable-ffprobe --disable-avdevice --enable-gpl --enable-libx264 \
        --enable-protocol=file,pipe --enable-demuxer=rawvideo,ogg,oma,wav \
        --enable-muxer=h264,wav,null --enable-decoder=rawvideo,vorbis,atrac3,pcm_s16le \
        --enable-encoder=libx264,pcm_s16le,wrapped_avframe \
        --enable-filter=scale,format,aformat,aresample,afade,anull,null
    make -j "$jobs" ffmpeg
    install -m 755 ffmpeg "$app/media/bin/ffmpeg"
)
cmake -S "$atrac_src" -B "$work/atracdenc" -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_OSX_ARCHITECTURES=x86_64 "-DLIBSNDFILE_INCLUDE_DIR=$sndfile_include" \
    "-DSNDFILE_LIBRARY=$sndfile"
cmake --build "$work/atracdenc" --target atracdenc --parallel "$jobs"
install -m 755 "$work/atracdenc/src/atracdenc" "$app/media/bin/atracdenc"
install_name_tool -change "$(otool -D "$sndfile" | sed -n '2p')" \
    '@executable_path/../../_internal/_soundfile_data/libsndfile_x86_64.dylib' "$app/media/bin/atracdenc"
codesign --force --sign - "$app/media/bin/atracdenc"
