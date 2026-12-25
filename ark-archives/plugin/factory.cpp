/*
    Decides when these plugins are used. Refusing (returning nullptr) makes Ark
    carry on with the next plugin for the file type, so the ones that come with
    Ark stay in place as a fallback.

    SPDX-License-Identifier: GPL-2.0-or-later
*/
#include "cliplugin.h"

#include <KPluginFactory>
#include <QFile>
#include <QFileInfo>
#include <QMimeDatabase>
#include <dlfcn.h>
#ifdef PLUGIN_EXTRA
#include <zip.h>
#endif

// libkerfuffle is private to Ark and may change with every feature release
// (26.12 -> 27.04). Loading a plugin built for another one could crash Dolphin,
// so compare the version in the library's real file name first.
static bool sameArkRelease()
{
    Dl_info info;
    if (!dladdr(static_cast<const void *>(&Kerfuffle::CliInterface::staticMetaObject), &info) || !info.dli_fname) {
        return false;
    }
    const QString real = QFileInfo(QFile::decodeName(info.dli_fname)).canonicalFilePath();
    const bool same = real.contains(QStringLiteral(".so." ARK_RELEASE "."));
    if (!same) {
        qWarning("ark-archives: built for Ark %s but found %s; using Ark's own plugins. Run build.sh again.", ARK_RELEASE, qPrintable(real));
    }
    return same;
}

#ifdef PLUGIN_EXTRA
// Only take over zip files that Ark's normal zip plugin (libzip) would refuse.
static bool libzipCannotRead(const QString &file)
{
    zip_t *z = zip_open(QFile::encodeName(file).constData(), ZIP_RDONLY, nullptr);
    if (!z) {
        return false;
    }
    bool unsupported = false;
    const zip_int64_t n = zip_get_num_entries(z, 0);
    for (zip_int64_t i = 0; i < n && !unsupported; ++i) {
        zip_stat_t st;
        if (zip_stat_index(z, i, 0, &st) != 0) {
            continue;
        }
        unsupported = ((st.valid & ZIP_STAT_COMP_METHOD) && !zip_compression_method_supported(st.comp_method, 0))
            || ((st.valid & ZIP_STAT_ENCRYPTION_METHOD) && st.encryption_method != ZIP_EM_NONE && !zip_encryption_method_supported(st.encryption_method, 0));
    }
    zip_discard(z);
    return unsupported;
}
#endif

class ArkArchivesFactory : public KPluginFactory
{
    Q_OBJECT
    Q_PLUGIN_METADATA(IID KPluginFactory_iid FILE PLUGIN_JSON)
    Q_INTERFACES(KPluginFactory)

protected:
    QObject *create(const char *, QWidget *, QObject *parent, const QVariantList &args) override
    {
        if (args.isEmpty() || !sameArkRelease()) {
            return nullptr;
        }
#ifdef PLUGIN_EXTRA
        const QString file = args.first().toString();
        if (QMimeDatabase().mimeTypeForFile(file).inherits(QStringLiteral("application/zip")) && !libzipCannotRead(file)) {
            return nullptr;
        }
#endif
        return new CliPlugin(parent, args);
    }
};

#include "factory.moc"
