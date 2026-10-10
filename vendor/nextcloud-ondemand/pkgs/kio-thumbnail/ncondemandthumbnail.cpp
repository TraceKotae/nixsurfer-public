// ncondemandthumbnail.cpp — a KIO::ThumbnailCreator (KF6) that gives Dolphin thumbnails on an
// on-demand Nextcloud mount without downloading the files.
//
// WHY: the account is mounted on demand (rclone VFS), so reading a file's bytes downloads it. KIO's
// own image and video thumbnailers read the file. This plugin claims the same image and video types
// and asks the server for its rendered preview instead; the file-reading plugins are switched off
// through [PreviewSettings] Plugins (module.nix), and a plugin absent from that list never runs.
//
// HOW: a thin shim. The work is done by the wrapped Python helper (thumbnailer.py), execed with the
// freedesktop argv <input-path> <output-png> <size-px>; this loads the PNG it writes. The helper
// decides from the path whether the file is on a mount, so the shim does not care.
//
// TIME: KIO gives a thumbnail five seconds, counted from before the worker is even asked
// (kio filepreviewjob.cpp), then kills the job; a worker still busy five seconds after that is
// killed outright and whatever it started is left running. So the helper gets kBudgetMs in total,
// is killed if it overstays, and is tied to this process so it cannot outlive the worker.
//
// @THUMBNAILER@ is replaced at build time with the helper's absolute store path (package.nix).
#include "ncondemandthumbnail.h"

#include <QDir>
#include <QElapsedTimer>
#include <QImage>
#include <QProcess>
#include <QTemporaryFile>

#include <KPluginFactory>

#include <csignal>
#include <sys/prctl.h>

static constexpr const char *kThumbnailer = "@THUMBNAILER@";
static constexpr int kBudgetMs = 4000; // below KIO's 5 s, above the helper's own 3.5 s deadline

K_PLUGIN_CLASS_WITH_JSON(NcOndemandThumbnail, "ncondemandthumbnail.json")

NcOndemandThumbnail::NcOndemandThumbnail(QObject *parent, const QVariantList &args)
    : KIO::ThumbnailCreator(parent, args)
{
}

KIO::ThumbnailResult NcOndemandThumbnail::create(const KIO::ThumbnailRequest &request)
{
    // The rclone mount is a local FUSE path. Anything that is not a local path is not ours.
    const QString path = request.url().toLocalFile();
    if (path.isEmpty()) {
        return KIO::ThumbnailResult::fail();
    }

    // targetSize() is already scaled by the device pixel ratio. The helper takes one edge length.
    const QSize target = request.targetSize();
    const int size = qMax(qMax(target.width(), target.height()), 64);

    // The helper writes a private temp PNG; KIO scales the image we hand back and caches it.
    QTemporaryFile out(QDir::tempPath() + QStringLiteral("/nc-ondemand-XXXXXX.png"));
    if (!out.open()) {
        return KIO::ThumbnailResult::fail();
    }
    const QString outPath = out.fileName();

    QElapsedTimer clock;
    clock.start();

    QProcess proc;
    proc.setProcessChannelMode(QProcess::ForwardedErrorChannel); // the helper's one-line reason lands in the worker's log
    proc.setChildProcessModifier([] {
        ::prctl(PR_SET_PDEATHSIG, SIGKILL); // the helper dies with the worker, whatever kills the worker
    });
    proc.start(QString::fromUtf8(kThumbnailer), {path, outPath, QString::number(size)});

    if (!proc.waitForStarted(kBudgetMs) || !proc.waitForFinished(qMax(1, kBudgetMs - int(clock.elapsed())))) {
        proc.kill();
        proc.waitForFinished(500);
        return KIO::ThumbnailResult::fail();
    }
    if (proc.exitStatus() != QProcess::NormalExit || proc.exitCode() != 0) {
        return KIO::ThumbnailResult::fail(); // the helper writes nothing on failure
    }

    const QImage img(outPath);
    return img.isNull() ? KIO::ThumbnailResult::fail() : KIO::ThumbnailResult::pass(img);
}

#include "ncondemandthumbnail.moc"
