// SPDX-License-Identifier: GPL-3.0-or-later
//
// GPU capture/encode helper for PadBridge.
//
// ddagrab (DXGI Desktop Duplication) produces D3D11 hardware frames. They are
// handed straight to h264_nvenc; no pixel ever crosses into Python. The helper
// writes framed H.264 access units to stdout:
//
//   uint32_be payload_size, uint64_be captured_unix_ms, uint8 key, payload
//
// A line "k" on stdin requests an IDR for the next captured frame. "q" exits.

#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <fcntl.h>
#include <io.h>

#include <atomic>
#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <thread>

extern "C" {
#include <libavcodec/avcodec.h>
#include <libavfilter/avfilter.h>
#include <libavfilter/buffersink.h>
#include <libavutil/error.h>
#include <libavutil/frame.h>
#include <libavutil/hwcontext.h>
#include <libavutil/log.h>
#include <libavutil/opt.h>
#include <libavutil/pixdesc.h>
}

namespace {

constexpr int kFpsDefault = 120;
constexpr int kBitrateKbpsDefault = 80000;
constexpr int kPacketHeaderSize = 13;

std::atomic<bool> g_key{false};
std::atomic<bool> g_quit{false};

void read_commands() {
    char c;
    while (_read(_fileno(stdin), &c, 1) == 1) {
        if (c == 'k' || c == 'K') g_key.store(true);
        if (c == 'q' || c == 'Q') {
            g_quit.store(true);
            break;
        }
    }
}

void log_stderr(void *, int level, const char *fmt, va_list vl) {
    if (level > AV_LOG_WARNING) return;
    vfprintf(stderr, fmt, vl);
    fflush(stderr);
}

const char *err_text(int err, char *buf, size_t size) {
    av_strerror(err, buf, size);
    return buf;
}

bool write_all(const void *data, size_t size) {
    const auto *p = static_cast<const uint8_t *>(data);
    while (size > 0) {
        unsigned long chunk = static_cast<unsigned long>(size > 1u << 30 ? 1u << 30 : size);
        int wrote = _write(_fileno(stdout), p, chunk);
        if (wrote <= 0) return false;
        p += wrote;
        size -= static_cast<size_t>(wrote);
    }
    return true;
}

void put_be32(uint8_t *p, uint32_t v) {
    p[0] = static_cast<uint8_t>(v >> 24);
    p[1] = static_cast<uint8_t>(v >> 16);
    p[2] = static_cast<uint8_t>(v >> 8);
    p[3] = static_cast<uint8_t>(v);
}

void put_be64(uint8_t *p, uint64_t v) {
    for (int i = 0; i < 8; ++i) p[i] = static_cast<uint8_t>(v >> (56 - i * 8));
}

bool write_packet(const AVPacket *pkt, uint64_t captured_ms, bool key) {
    if (pkt->size <= 0 || pkt->size > INT32_MAX) return false;
    uint8_t header[kPacketHeaderSize];
    put_be32(header, static_cast<uint32_t>(pkt->size));
    put_be64(header + 4, captured_ms);
    header[12] = key ? 1 : 0;
    return write_all(header, sizeof(header)) && write_all(pkt->data, pkt->size);
}

struct Options {
    int output_idx = 0;
    int fps = kFpsDefault;
    int bitrate_kbps = kBitrateKbpsDefault;
    int width = 0;
    int height = 0;
    int mouse = 1;
    bool stats = false;
};

bool parse_int(const char *text, int *out) {
    char *end = nullptr;
    long value = std::strtol(text, &end, 10);
    if (!end || *end) return false;
    *out = static_cast<int>(value);
    return true;
}

bool parse_options(int argc, char **argv, Options *o) {
    for (int i = 1; i < argc; ++i) {
        if (!std::strcmp(argv[i], "--version")) {
            std::printf("padbridge-gpu-capture 1\n");
            return false;
        }
        if (!std::strcmp(argv[i], "--stats")) {
            o->stats = true;
            continue;
        }
        if (i + 1 >= argc) return false;
        const char *value = argv[++i];
        if (!std::strcmp(argv[i - 1], "--output-idx")) {
            if (!parse_int(value, &o->output_idx)) return false;
        } else if (!std::strcmp(argv[i - 1], "--fps")) {
            if (!parse_int(value, &o->fps)) return false;
        } else if (!std::strcmp(argv[i - 1], "--bitrate-kbps")) {
            if (!parse_int(value, &o->bitrate_kbps)) return false;
        } else if (!std::strcmp(argv[i - 1], "--width")) {
            if (!parse_int(value, &o->width)) return false;
        } else if (!std::strcmp(argv[i - 1], "--height")) {
            if (!parse_int(value, &o->height)) return false;
        } else if (!std::strcmp(argv[i - 1], "--mouse")) {
            if (!parse_int(value, &o->mouse)) return false;
        } else {
            return false;
        }
    }
    return o->fps > 0 && o->fps <= 240 && o->bitrate_kbps > 0 &&
           o->output_idx >= 0 && o->width > 0 && o->height > 0;
}

class Encoder {
public:
    Encoder(const Options &o, AVFrame *first) : options(o) {
        const AVCodec *codec = avcodec_find_encoder_by_name("h264_nvenc");
        if (!codec) throw "h264_nvenc is unavailable";
        ctx = avcodec_alloc_context3(codec);
        if (!ctx) throw "cannot allocate the encoder context";
        ctx->width = o.width;
        ctx->height = o.height;
        ctx->time_base = AVRational{1, o.fps};
        ctx->framerate = AVRational{o.fps, 1};
        ctx->pix_fmt = static_cast<AVPixelFormat>(first->format);
        ctx->bit_rate = static_cast<int64_t>(o.bitrate_kbps) * 1000;
        ctx->gop_size = o.fps * 2;
        ctx->max_b_frames = 0;
        ctx->hw_frames_ctx = av_buffer_ref(first->hw_frames_ctx);
        if (!ctx->hw_frames_ctx) throw "cannot reference the D3D11 frame pool";

        AVDictionary *opts = nullptr;
        av_dict_set(&opts, "preset", o.fps >= 90 ? "p1" : "p4", 0);
        av_dict_set(&opts, "tune", "ull", 0);
        av_dict_set(&opts, "zerolatency", "1", 0);
        av_dict_set(&opts, "rc", "cbr", 0);
        av_dict_set(&opts, "forced-idr", "1", 0);
        av_dict_set(&opts, "delay", "0", 0);
        av_dict_set(&opts, "rc-lookahead", "0", 0);
        av_dict_set(&opts, "intra-refresh", "1", 0);
        av_dict_set(&opts, "profile", "high", 0);
        std::string bufsize = std::to_string(std::max<int64_t>(
            1, static_cast<int64_t>(o.bitrate_kbps) * 1000 * 4 / o.fps));
        av_dict_set(&opts, "bufsize", bufsize.c_str(), 0);
        int ret = avcodec_open2(ctx, codec, &opts);
        av_dict_free(&opts);
        if (ret < 0) throw "cannot open h264_nvenc";
        packet = av_packet_alloc();
        if (!packet) throw "cannot allocate an H.264 packet";
    }

    ~Encoder() {
        av_packet_free(&packet);
        avcodec_free_context(&ctx);
    }

    bool send(AVFrame *frame, uint64_t captured_ms) {
        if (g_key.exchange(false)) {
            frame->pict_type = AV_PICTURE_TYPE_I;
            frame->flags |= AV_FRAME_FLAG_KEY;
        }
        frame->pts = pts++;
        frame->time_base = ctx->time_base;
        int ret = avcodec_send_frame(ctx, frame);
        if (ret < 0) return false;
        for (;;) {
            ret = avcodec_receive_packet(ctx, packet);
            if (ret == AVERROR(EAGAIN) || ret == AVERROR_EOF) return true;
            if (ret < 0) return false;
            bool ok = write_packet(packet, captured_ms,
                                   (packet->flags & AV_PKT_FLAG_KEY) != 0);
            av_packet_unref(packet);
            if (!ok) return false;
        }
    }

    void flush() {
        if (avcodec_send_frame(ctx, nullptr) < 0) return;
        for (;;) {
            int ret = avcodec_receive_packet(ctx, packet);
            if (ret < 0) break;
            write_packet(packet, now_ms(), (packet->flags & AV_PKT_FLAG_KEY) != 0);
            av_packet_unref(packet);
        }
    }

    static uint64_t now_ms() {
        using namespace std::chrono;
        return duration_cast<milliseconds>(system_clock::now().time_since_epoch()).count();
    }

private:
    Options options;
    AVCodecContext *ctx = nullptr;
    AVPacket *packet = nullptr;
    int64_t pts = 0;
};

} // namespace

int main(int argc, char **argv) {
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
    av_log_set_level(AV_LOG_WARNING);
    av_log_set_callback(log_stderr);

    Options options;
    for (int i = 1; i < argc; ++i) {
        if (!std::strcmp(argv[i], "--version") && argc == 2) {
            std::printf("padbridge-gpu-capture 1\n");
            return 0;
        }
    }
    if (!parse_options(argc, argv, &options)) {
        std::fprintf(stderr, "usage: gpu_capture --output-idx N --fps N --bitrate-kbps N "
                             "--width W --height H [--mouse 0|1]\n");
        return 2;
    }

    std::thread input_thread(read_commands);
    input_thread.detach();

    AVFilterGraph *graph = avfilter_graph_alloc();
    AVFilterContext *src = nullptr;
    AVFilterContext *sink = nullptr;
    AVFrame *frame = nullptr;
    char eb[AV_ERROR_MAX_STRING_SIZE];
    int ret = 0;
    auto fail = [&](const char *message) {
        std::fprintf(stderr, "gpu_capture: %s\n", message);
        return 1;
    };
    if (!graph) return fail("cannot allocate the filter graph");

    // ddagrab paces with a sleep before each grab. Asking it for exactly the
    // target rate therefore loses one capture interval to that sleep. Poll a
    // little faster and let the token bucket below select the target rate.
    // Never let ddagrab's own pacing sleep become the frame-rate ceiling. At
    // 1000 Hz it duplicates the last desktop frame when DDA has nothing new;
    // the accumulator below picks the requested output rate.
    int capture_fps = std::max(1000, options.fps * 2);
    std::string filter_args = "output_idx=" + std::to_string(options.output_idx) +
                              ":framerate=" + std::to_string(capture_fps) +
                              ":draw_mouse=" + std::to_string(options.mouse);
    ret = avfilter_graph_create_filter(&src, avfilter_get_by_name("ddagrab"), "ddagrab",
                                       filter_args.c_str(), nullptr, graph);
    if (ret < 0) {
        std::fprintf(stderr, "gpu_capture: ddagrab: %s\n", err_text(ret, eb, sizeof(eb)));
        avfilter_graph_free(&graph);
        return 1;
    }
    ret = avfilter_graph_create_filter(&sink, avfilter_get_by_name("buffersink"), "sink",
                                       nullptr, nullptr, graph);
    if (ret < 0) {
        std::fprintf(stderr, "gpu_capture: buffersink: %s\n", err_text(ret, eb, sizeof(eb)));
        avfilter_graph_free(&graph);
        return 1;
    }
    ret = avfilter_link(src, 0, sink, 0);
    if (ret < 0) {
        std::fprintf(stderr, "gpu_capture: link: %s\n", err_text(ret, eb, sizeof(eb)));
        avfilter_graph_free(&graph);
        return 1;
    }
    ret = avfilter_graph_config(graph, nullptr);
    if (ret < 0) {
        std::fprintf(stderr, "gpu_capture: graph config: %s\n", err_text(ret, eb, sizeof(eb)));
        avfilter_graph_free(&graph);
        return 1;
    }

    frame = av_frame_alloc();
    if (!frame) {
        avfilter_graph_free(&graph);
        return fail("cannot allocate a video frame");
    }
    ret = av_buffersink_get_frame(sink, frame);
    if (ret < 0) {
        std::fprintf(stderr, "gpu_capture: first frame: %s\n", err_text(ret, eb, sizeof(eb)));
        av_frame_free(&frame);
        avfilter_graph_free(&graph);
        return 1;
    }
    if (frame->width != options.width || frame->height != options.height ||
        frame->format != AV_PIX_FMT_D3D11 || !frame->hw_frames_ctx) {
        std::fprintf(stderr, "gpu_capture: expected %dx%d D3D11, got %dx%d %s\n",
                     options.width, options.height, frame->width, frame->height,
                     av_get_pix_fmt_name(static_cast<AVPixelFormat>(frame->format)));
        av_frame_free(&frame);
        avfilter_graph_free(&graph);
        return 1;
    }

    Encoder *encoder = nullptr;
    try {
        encoder = new Encoder(options, frame);
    } catch (const char *message) {
        std::fprintf(stderr, "gpu_capture: %s\n", message);
        av_frame_free(&frame);
        avfilter_graph_free(&graph);
        return 1;
    }

    bool ok = true;
    const int64_t period_ns = 1000000000LL / options.fps;
    int64_t accumulator_ns = period_ns;
    auto last = std::chrono::steady_clock::now();
    int captured_count = 0;
    int encoded_count = 0;
    double encode_ms = 0.0;
    auto stats_last = last;
    while (!g_quit.load()) {
        auto now = std::chrono::steady_clock::now();
        int64_t elapsed_ns = std::chrono::duration_cast<std::chrono::nanoseconds>(now - last).count();
        last = now;
        accumulator_ns = std::min(period_ns * 4, accumulator_ns + elapsed_ns);
        captured_count++;
        if (accumulator_ns >= period_ns) {
            accumulator_ns -= period_ns;
            auto encode_start = std::chrono::steady_clock::now();
            if (!encoder->send(frame, Encoder::now_ms())) {
                ok = false;
                break;
            }
            encode_ms += std::chrono::duration<double, std::milli>(
                std::chrono::steady_clock::now() - encode_start).count();
            encoded_count++;
        }
        av_frame_unref(frame);
        do {
            ret = av_buffersink_get_frame(sink, frame);
            if (ret == AVERROR(EAGAIN) && !g_quit.load()) {
                std::this_thread::sleep_for(std::chrono::milliseconds(1));
            }
        } while (ret == AVERROR(EAGAIN) && !g_quit.load());
        if (ret < 0) {
            if (ret == AVERROR(EAGAIN)) continue;
            std::fprintf(stderr, "gpu_capture: capture: %s\n", err_text(ret, eb, sizeof(eb)));
            ok = false;
            break;
        }
        if (options.stats) {
            auto now2 = std::chrono::steady_clock::now();
            double since = std::chrono::duration<double>(now2 - stats_last).count();
            if (since >= 1.0) {
                std::fprintf(stderr, "stats: captured=%d encoded=%d encode_ms=%.2f\n",
                             captured_count, encoded_count,
                             encoded_count ? encode_ms / encoded_count : 0.0);
                captured_count = encoded_count = 0;
                encode_ms = 0.0;
                stats_last = now2;
            }
        }
    }
    if (ok && g_quit.load()) encoder->flush();

    delete encoder;
    av_frame_free(&frame);
    avfilter_graph_free(&graph);
    return ok ? 0 : 1;
}
