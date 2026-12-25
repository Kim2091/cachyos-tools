/*
    SPDX-FileCopyrightText: 2009 Harald Hvaal <haraldhv@stud.ntnu.no>
    SPDX-FileCopyrightText: 2009-2010 Raphael Kubo da Costa <rakuco@FreeBSD.org>
    SPDX-FileCopyrightText: 2016 Vladyslav Batyrenko <mvlabat@gmail.com>

    SPDX-License-Identifier: GPL-2.0-or-later
*/

#ifndef CLIPLUGIN_H
#define CLIPLUGIN_H

#include "cliinterface.h"

class CliPlugin : public Kerfuffle::CliInterface
{
    Q_OBJECT

public:
    explicit CliPlugin(QObject *parent, const QVariantList &args);
    ~CliPlugin() override;

    void resetParsing() override;
    bool readListLine(const QString &line) override;
    bool readExtractLine(const QString &line) override;
    bool readDeleteLine(const QString &line) override;
    bool isPasswordPrompt(const QString &line) override;
    bool isWrongPasswordMsg(const QString &line) override;
    bool isCorruptArchiveMsg(const QString &line) override;
    bool isDiskFullMsg(const QString &line) override;
    bool isFileExistsMsg(const QString &line) override;
    bool isFileExistsFileName(const QString &line) override;

    bool extractFiles(const QList<Kerfuffle::Archive::Entry *> &files,
                      const QString &destinationDirectory,
                      const Kerfuffle::ExtractionOptions &options) override;
    bool addFiles(const QList<Kerfuffle::Archive::Entry *> &files,
                  const Kerfuffle::Archive::Entry *destination,
                  const Kerfuffle::CompressionOptions &options,
                  uint numberOfEntriesToAdd = 0) override;
    bool hasBatchExtractionProgress() const override;

protected:
    bool handleLine(const QString &line) override;

protected Q_SLOTS:
    void readStdout(bool handleAll = false) override;

private:
    /** Asks for the password until 7z accepts it. False if the user cancels. */
    bool askForWorkingPassword();
    /** Tries @p password without writing any files. */
    bool passwordWorks(const QString &password) const;
    void finishEntry();
    enum ArchiveType {
        ArchiveType7z = 0,
        ArchiveTypeBZip2,
        ArchiveTypeGZip,
        ArchiveTypeXz,
        ArchiveTypeTar,
        ArchiveTypeZip,
        ArchiveTypeRar,
    } m_archiveType;

    enum ParseState {
        ParseStateTitle = 0,
        ParseStateHeader,
        ParseStateArchiveInformation,
        ParseStateComment,
        ParseStateEntryInformation,
    } m_parseState;

    enum BinaryVariant {
        Undefined = 0,
        P7zip,
        Upstream7zip,
    } m_binaryVariant;

    void setupCliProperties();
    void handleMethods(const QStringList &methods);
    void fixDirectoryFullName();

    int m_linesComment;
    Kerfuffle::Archive::Entry *m_currentArchiveEntry;
    bool m_isFirstInformationEntry;

    bool m_solid = false;
    /** Small encrypted file used to try passwords on. Empty if there is none. */
    QString m_probeFile;
    qulonglong m_probeSize = 0;
    /** First problem 7z reported while unpacking. */
    QString m_firstError;
};

#endif // CLIPLUGIN_H
