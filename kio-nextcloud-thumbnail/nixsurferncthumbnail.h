// nixsurferncthumbnail.h — declaration for the no-download Nextcloud KIO thumbnailer.
// See nixsurferncthumbnail.cpp for the design rationale (ADR-0014).
#pragma once

#include <KIO/ThumbnailCreator>

// KIO::ThumbnailCreator is the modern KF6 interface (the KF5 `ThumbCreator` is deprecated). KIO
// runs it out-of-process in the `thumbnail` worker — un-sandboxed, with network access — which is
// exactly what lets the wrapped script fetch server previews (unlike GNOME's bwrap'd thumbnailers).
class NixsurferNcThumbnail : public KIO::ThumbnailCreator
{
    Q_OBJECT

public:
    NixsurferNcThumbnail(QObject *parent, const QVariantList &args);
    ~NixsurferNcThumbnail() override = default;

    KIO::ThumbnailResult create(const KIO::ThumbnailRequest &request) override;
};
