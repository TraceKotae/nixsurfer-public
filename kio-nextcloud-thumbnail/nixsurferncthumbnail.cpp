// nixsurferncthumbnail.cpp — a KIO::ThumbnailCreator (KF6) that gives Dolphin no-download
// thumbnails for the on-demand Nextcloud mount, the same way PCManFM-Qt used to via libfm-qt.
//
// WHY THIS EXISTS (see ADR-0014, supersedes ADR-0013): the Nextcloud account is mounted on demand
// (rclone VFS, modules/nextcloud-mount.nix); READING a file's bytes downloads it. Thumbnails must
// therefore come from the server's preview endpoint, never from reading the mounted file. Dolphin
// thumbnails via KIO plugins, and KIO's built-ins (imagethumbnail/jpegthumbnail/ffmpegthumbs) all
// read the file = download it. They cannot be out-prioritised by registration (they claim explicit
// MIME types; ties break on non-deterministic plugin load order on Nix). So we ship our OWN plugin
// for those types AND disable the built-ins *for Dolphin* via /etc/xdg/dolphinrc's
// [PreviewSettings] Plugins= list (see modules/nextcloud-filemanager.nix). A plugin absent from
// that list never handles its MIME types, so this one wins deterministically.
//
// HOW: this is a thin shim. All the real logic (resolve the Nextcloud fileId, fetch the server
// preview without reading the file on the mount, or delegate to gdk-pixbuf/ffmpeg OFF the mount)
// already lives in the proven Python thumbnailer (modules/nextcloud-thumbnailer.py), wrapped as
// `nixsurfer-nc-thumbnailer` with NC_MOUNT/NC_SERVER/NC_USER/... baked in. We just exec it with the
// freedesktop `%i %o %s` argv (input-path, output-file, size-px), then load the PNG it writes. The
// script decides mount-vs-off-mount itself from the path, so this shim is path-agnostic.
//
// @THUMBNAILER@ is replaced at build time (postPatch substituteInPlace) with the wrapped script's
// absolute /nix/store path — see the ncKioThumbnail derivation in modules/nextcloud-filemanager.nix.
#include "nixsurferncthumbnail.h"

#include <QDir>
#include <QImage>
#include <QProcess>
#include <QTemporaryFile>

#include <KPluginFactory>

// Absolute Nix-store path of the wrapped Python thumbnailer (substituted at build time).
static constexpr const char *kThumbnailer = "@THUMBNAILER@";

K_PLUGIN_CLASS_WITH_JSON(NixsurferNcThumbnail, "nixsurferncthumbnail.json")

NixsurferNcThumbnail::NixsurferNcThumbnail(QObject *parent, const QVariantList &args)
    : KIO::ThumbnailCreator(parent, args)
{
}

KIO::ThumbnailResult NixsurferNcThumbnail::create(const KIO::ThumbnailRequest &request)
{
    // The rclone mount is a local FUSE path, so a local path is what we expect. Non-local URLs
    // (e.g. remote KIO slaves) aren't ours — fail so KIO falls through to whatever else applies.
    const QString path = request.url().toLocalFile();
    if (path.isEmpty()) {
        return KIO::ThumbnailResult::fail();
    }

    // targetSize() is already device-pixel-ratio scaled (per the KF6 header). The freedesktop `%s`
    // is a single edge length; pass the larger edge, with a sane floor.
    const QSize target = request.targetSize();
    const int size = qMax(qMax(target.width(), target.height()), 64);

    // Output goes to a private temp PNG that the script writes; we load it back into a QImage and
    // hand it to KIO, which downscales (if needed) and writes the shared freedesktop cache entry.
    QTemporaryFile out(QDir::tempPath() + QStringLiteral("/nixsurfer-nc-XXXXXX.png"));
    if (!out.open()) {
        return KIO::ThumbnailResult::fail();
    }
    const QString outPath = out.fileName();

    // nixsurfer-nc-thumbnailer <input-path> <output-file> <size-px>   (freedesktop %i %o %s)
    QProcess proc;
    proc.setProcessChannelMode(QProcess::ForwardedErrorChannel); // surface the script's stderr in the worker log
    proc.start(QString::fromUtf8(kThumbnailer), {path, outPath, QString::number(size)});

    // A cold mount can make the first server-preview fetch slow; cap it so a hang yields a generic
    // icon rather than wedging the thumbnail worker.
    if (!proc.waitForStarted(5000) || !proc.waitForFinished(60000)) {
        proc.kill();
        proc.waitForFinished(2000);
        return KIO::ThumbnailResult::fail();
    }
    if (proc.exitStatus() != QProcess::NormalExit || proc.exitCode() != 0) {
        return KIO::ThumbnailResult::fail(); // the script writes nothing on failure
    }

    const QImage img(outPath);
    return img.isNull() ? KIO::ThumbnailResult::fail() : KIO::ThumbnailResult::pass(img);
}

#include "nixsurferncthumbnail.moc"
