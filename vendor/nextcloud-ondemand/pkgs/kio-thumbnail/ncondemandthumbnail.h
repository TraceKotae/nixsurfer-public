// ncondemandthumbnail.h — the no-download thumbnail plugin for on-demand Nextcloud mounts.
// See ncondemandthumbnail.cpp for why it exists and what it promises.
#pragma once

#include <KIO/ThumbnailCreator>

// KIO::ThumbnailCreator is the KF6 interface. KIO runs it out of process, in its `thumbnail`
// worker, which is not sandboxed and has network access: that is what lets the helper ask the
// server for a preview.
class NcOndemandThumbnail : public KIO::ThumbnailCreator
{
    Q_OBJECT

public:
    NcOndemandThumbnail(QObject *parent, const QVariantList &args);
    ~NcOndemandThumbnail() override = default;

    KIO::ThumbnailResult create(const KIO::ThumbnailRequest &request) override;
};
