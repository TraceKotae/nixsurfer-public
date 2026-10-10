// nc-ondemand-probe — asks Qt and KDE the three questions the no-download promise rests on, in the
// same libraries the file manager uses, and prints their answers. The self-test reads them.
//
//   probe mime <file-name>...   whether Qt settles a file's type from its NAME, or reads the file.
//                               Qt is handed a device that notices being opened and asked the way KIO asks
//                               (QMimeDatabase, name and data); a name that names no type, or more
//                               than one at ANY weight, makes it read the first 16 KiB.
//   probe slow <path>...        whether KDE treats the path as a slow (network) file system
//                               (KFileSystemType, fed by ~/.config/network_mounts).
//   probe plugins               installed thumbnail plugins, and the list Dolphin is allowed to use.
#include <QBuffer>
#include <QCoreApplication>
#include <QMimeDatabase>
#include <QTextStream>

#include <KConfig>
#include <KConfigGroup>
#include <KFileSystemType>
#include <KPluginMetaData>

// A file stand-in that knows whether anything opened it. Qt opens the device only once the name
// has failed to settle the type; with a real file that open is the read this is all about.
class WatchedDevice : public QBuffer
{
public:
    int opens = 0;

    bool open(OpenMode mode) override
    {
        ++opens;
        return QBuffer::open(mode);
    }
};

int main(int argc, char **argv)
{
    QCoreApplication app(argc, argv);
    QTextStream out(stdout);
    const QStringList args = app.arguments().mid(1);
    const QString mode = args.value(0);

    if (mode == QLatin1String("mime") && args.size() > 1) {
        const QMimeDatabase db;
        for (const QString &name : args.mid(1)) {
            WatchedDevice device;
            device.setData(QByteArray(64, '\0'));
            const QMimeType type = db.mimeTypeForFileNameAndData(name, &device);
            out << name << '\t' << (device.opens == 0 ? "by-name" : "reads-content") << '\t' << type.name() << '\n';
        }
        return 0;
    }
    if (mode == QLatin1String("slow") && args.size() > 1) {
        for (const QString &path : args.mid(1)) {
            const KFileSystemType::Type type = KFileSystemType::fileSystemType(path);
            const bool slow = type == KFileSystemType::Nfs || type == KFileSystemType::Smb;
            out << path << '\t' << (slow ? "slow" : "local") << '\t' << KFileSystemType::fileSystemName(type) << '\n';
        }
        return 0;
    }
    if (mode == QLatin1String("plugins")) {
        QStringList installed;
        const auto plugins = KPluginMetaData::findPlugins(QStringLiteral("kf6/thumbcreator"));
        for (const KPluginMetaData &plugin : plugins) {
            installed << plugin.pluginId();
        }
        installed.sort();
        const KConfig dolphinrc(QStringLiteral("dolphinrc"));
        const KConfigGroup group = dolphinrc.group(QStringLiteral("PreviewSettings"));
        out << "installed\t" << installed.join(QLatin1Char(',')) << '\n';
        out << "allowed\t" << group.readEntry("Plugins", QStringList()).join(QLatin1Char(',')) << '\n';
        out << "allowed-immutable\t" << (group.isEntryImmutable("Plugins") ? "yes" : "no") << '\n';
        return 0;
    }
    QTextStream(stderr) << "usage: nc-ondemand-probe mime <name>... | slow <path>... | plugins\n";
    return 64;
}
