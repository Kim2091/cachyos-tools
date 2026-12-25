/*
    SPDX-FileCopyrightText: 2009 Harald Hvaal <haraldhv@stud.ntnu.no>
    SPDX-FileCopyrightText: 2009-2011 Raphael Kubo da Costa <rakuco@FreeBSD.org>
    SPDX-FileCopyrightText: 2016 Vladyslav Batyrenko <mvlabat@gmail.com>

    SPDX-License-Identifier: GPL-2.0-or-later

    Changed copy of Ark's own 7z plugin. Differences: asks again after a wrong
    password and tries it before writing files, reports failed unpacking, opens
    rar 5 archives, shows progress, and offers zstd, Brotli and LZ4.
*/

#include "cliplugin.h"
#include "queries.h"

#include <QDateTime>
#include <QDir>
#include <QEventLoop>
#include <QLoggingCategory>
#include <QProcess>
#include <QRegularExpression>

#include <KLocalizedString>
#include <KPtyDevice>
#include <KPtyProcess>

using namespace Kerfuffle;

Q_LOGGING_CATEGORY(ARK_LOG, "ark.7zip", QtWarningMsg)

// What a terminal would show for a line in which 7z has drawn its percentage
// and erased it again with backspaces.
static QString asShown(const QString &raw)
{
    if (!raw.contains(QLatin1Char('\b')) && !raw.contains(QLatin1Char('\r'))) {
        return raw;
    }
    QString out;
    qsizetype pos = 0;
    for (const QChar c : raw) {
        if (c == QLatin1Char('\b')) {
            pos = qMax<qsizetype>(0, pos - 1);
        } else if (c == QLatin1Char('\r')) {
            pos = 0;
        } else {
            if (pos < out.size()) {
                out[pos] = c;
            } else {
                out.append(c);
            }
            ++pos;
        }
    }
    // Blanks left over from erasing, but keep the one after a question.
    return pos == 0 ? out.trimmed() : out;
}

CliPlugin::CliPlugin(QObject *parent, const QVariantList &args)
    : CliInterface(parent, args)
    , m_archiveType(ArchiveType7z)
    , m_parseState(ParseStateTitle)
    , m_binaryVariant(Undefined)
    , m_linesComment(0)
    , m_isFirstInformationEntry(true)
{
    qCDebug(ARK_LOG) << "Loaded cli_7z plugin";

    setListEmptyLines(true); // an empty line ends each entry in the listing
    setupCliProperties();
}

CliPlugin::~CliPlugin()
{
}

void CliPlugin::resetParsing()
{
    m_parseState = ParseStateTitle;
    m_comment.clear();
    m_numberOfVolumes = 0;
    m_isFirstInformationEntry = true;
    m_solid = false;
    m_probeFile.clear();
    m_probeSize = 0;
}

void CliPlugin::setupCliProperties()
{
    qCDebug(ARK_LOG) << "Setting up parameters...";

    if (m_binaryVariant == Undefined) {
        qCDebug(ARK_LOG) << "Checking 7z variant...";
        QProcess process;
        process.setProgram(QStringLiteral("7z"));
        process.start();
        process.waitForFinished(500);
        const QString output = QString::fromUtf8(process.readAllStandardOutput());
        if (output.contains(QLatin1String("p7zip"))) {
            qCDebug(ARK_LOG) << "Detected p7zip variant.";
            m_binaryVariant = P7zip;
        } else if (output.contains(QLatin1String("7-Zip"))) {
            qCDebug(ARK_LOG) << "Detected upstream 7-Zip variant.";
            m_binaryVariant = Upstream7zip;
        }
    }

    m_cliProps->setProperty("captureProgress", false);

    m_cliProps->setProperty("addProgram", QStringLiteral("7z"));
    QStringList addSwitch = {QStringLiteral("a")};
    if (m_binaryVariant == P7zip) {
        addSwitch << QStringLiteral("-l");
    }
    m_cliProps->setProperty("addSwitch", addSwitch);

    m_cliProps->setProperty("deleteProgram", QStringLiteral("7z"));
    m_cliProps->setProperty("deleteSwitch", QStringLiteral("d"));

    m_cliProps->setProperty("extractProgram", QStringLiteral("7z"));
    m_cliProps->setProperty("extractSwitch", QStringList{QStringLiteral("x"), QStringLiteral("-bsp1")});
    m_cliProps->setProperty("extractSwitchNoPreserve", QStringList{QStringLiteral("e"), QStringLiteral("-bsp1")});

    m_cliProps->setProperty("listProgram", QStringLiteral("7z"));
    m_cliProps->setProperty("listSwitch", QStringList{QStringLiteral("l"), QStringLiteral("-slt")});

    m_cliProps->setProperty("moveProgram", QStringLiteral("7z"));
    m_cliProps->setProperty("moveSwitch", QStringLiteral("rn"));

    m_cliProps->setProperty("testProgram", QStringLiteral("7z"));
    m_cliProps->setProperty("testSwitch", QStringLiteral("t"));

    m_cliProps->setProperty("passwordSwitch", QStringList{QStringLiteral("-p$Password")});
    m_cliProps->setProperty("passwordSwitchHeaderEnc", QStringList{QStringLiteral("-p$Password"), QStringLiteral("-mhe=on")});
    m_cliProps->setProperty("compressionLevelSwitch", QStringLiteral("-mx=$CompressionLevel"));
    m_cliProps->setProperty("compressionMethodSwitch",
                            QHash<QString, QVariant>{{QStringLiteral("application/x-7z-compressed"), QStringLiteral("-m0=$CompressionMethod")},
                                                     {QStringLiteral("application/zip"), QStringLiteral("-mm=$CompressionMethod")}});
    m_cliProps->setProperty("encryptionMethodSwitch",
                            QHash<QString, QVariant>{{QStringLiteral("application/x-7z-compressed"), QString()},
                                                     {QStringLiteral("application/zip"), QStringLiteral("-mem=$EncryptionMethod")}});
    m_cliProps->setProperty("multiVolumeSwitch", QStringLiteral("-v$VolumeSizek"));
    m_cliProps->setProperty("testPassedPatterns", QStringList{QStringLiteral("^Everything is Ok$")});
    m_cliProps->setProperty("fileExistsFileNameRegExp", QStringList{QStringLiteral("^file \\./(.*)$"), QStringLiteral("^  Path:     \\./(.*)$")});
    m_cliProps->setProperty("fileExistsInput",
                            QStringList{
                                QStringLiteral("Y"), // Overwrite
                                QStringLiteral("N"), // Skip
                                QStringLiteral("A"), // Overwrite all
                                QStringLiteral("S"), // Autoskip
                                QStringLiteral("Q"), // Cancel
                            });
    m_cliProps->setProperty("multiVolumeSuffix", QStringList{QStringLiteral("$Suffix.001")});
    m_cliProps->setProperty("argumentDelimiterSwitch", QStringLiteral("--"));
}

void CliPlugin::fixDirectoryFullName()
{
    if (m_currentArchiveEntry->isDir()) {
        const QString directoryName = m_currentArchiveEntry->fullPath();
        if (!directoryName.endsWith(QLatin1Char('/'))) {
            m_currentArchiveEntry->setProperty("fullPath", QString(directoryName + QLatin1Char('/')));
        }
    }
}

bool CliPlugin::readListLine(const QString &line)
{
    static const QLatin1String archiveInfoDelimiter1("--"); // 7z 9.13+
    static const QLatin1String archiveInfoDelimiter2("----"); // 7z 9.04
    static const QLatin1String entryInfoDelimiter("----------");

    if (line.startsWith(QLatin1String("Open ERROR: Can not open the file as [7z] archive"))) {
        Q_EMIT error(i18n("Listing the archive failed."));
        return false;
    }

    static const QRegularExpression rxVersionLine(QStringLiteral("^p7zip Version ([\\d\\.]+) .*$"));
    static const QRegularExpression rxVersionLine7z(QStringLiteral("^7-Zip(?: \\(\\w\\))? ([\\d\\.]+) .*$"));
    QRegularExpressionMatch matchVersion;

    switch (m_parseState) {
    case ParseStateTitle:
        matchVersion = rxVersionLine.match(line);
        if (matchVersion.hasMatch()) {
            m_parseState = ParseStateHeader;
            const QString p7zipVersion = matchVersion.captured(1);
            qCDebug(ARK_LOG) << "p7zip version" << p7zipVersion << "detected";
            break;
        }
        matchVersion = rxVersionLine7z.match(line);
        if (matchVersion.hasMatch()) {
            m_parseState = ParseStateHeader;
            const QString l7zipVersion = matchVersion.captured(1);
            qCDebug(ARK_LOG) << "7zip version" << l7zipVersion << "detected";
            break;
        }
        break;

    case ParseStateHeader:
        if (line.startsWith(QLatin1String("Listing archive:"))) {
            qCDebug(ARK_LOG) << "Archive name: " << line.right(line.size() - 16).trimmed();
        } else if ((line == archiveInfoDelimiter1) || (line == archiveInfoDelimiter2)) {
            m_parseState = ParseStateArchiveInformation;
        } else if (line.contains(QLatin1String("Error: "))) {
            qCWarning(ARK_LOG) << line.mid(7);
        }
        break;

    case ParseStateArchiveInformation:
        if (line == entryInfoDelimiter) {
            m_parseState = ParseStateEntryInformation;

        } else if (line.startsWith(QLatin1String("Type = "))) {
            const QString type = line.mid(7).trimmed();
            qCDebug(ARK_LOG) << "Archive type: " << type;

            if (type == QLatin1String("7z")) {
                m_archiveType = ArchiveType7z;
            } else if (type == QLatin1String("bzip2")) {
                m_archiveType = ArchiveTypeBZip2;
            } else if (type == QLatin1String("gzip")) {
                m_archiveType = ArchiveTypeGZip;
            } else if (type == QLatin1String("xz")) {
                m_archiveType = ArchiveTypeXz;
            } else if (type == QLatin1String("tar")) {
                m_archiveType = ArchiveTypeTar;
            } else if (type == QLatin1String("zip")) {
                m_archiveType = ArchiveTypeZip;
            } else if (type == QLatin1String("Rar") || type == QLatin1String("Rar5")) {
                m_archiveType = ArchiveTypeRar;
            } else if (type == QLatin1String("Split")) {
                setMultiVolume(true);
            } else {
                // Should not happen
                qCWarning(ARK_LOG) << "Unsupported archive type";
                return false;
            }

        } else if (line.startsWith(QLatin1String("Solid = "))) {
            m_solid = line.at(8) == QLatin1Char('+');

        } else if (line.startsWith(QLatin1String("Volumes = "))) {
            m_numberOfVolumes = line.section(QLatin1Char('='), 1).trimmed().toInt();
            if (m_archiveType == ArchiveTypeRar && m_numberOfVolumes > 1) {
                setMultiVolume(true);
            }

        } else if (line.startsWith(QLatin1String("Method = "))) {
            QStringList methods = line.section(QLatin1Char('='), 1).trimmed().split(QLatin1Char(' '), Qt::SkipEmptyParts);
            handleMethods(methods);

        } else if (line.startsWith(QLatin1String("Comment = "))) {
            m_parseState = ParseStateComment;
            m_comment.append(line.section(QLatin1Char('='), 1) + QLatin1Char('\n'));
        }
        break;

    case ParseStateComment:
        if (line == entryInfoDelimiter) {
            m_parseState = ParseStateEntryInformation;
            if (!m_comment.trimmed().isEmpty()) {
                m_comment = m_comment.trimmed();
                m_linesComment = m_comment.count(QLatin1Char('\n')) + 1;
                qCDebug(ARK_LOG) << "Found a comment with" << m_linesComment << "lines";
            }
        } else {
            m_comment.append(line + QLatin1Char('\n'));
        }
        break;

    case ParseStateEntryInformation:
        if (line.isEmpty()) {
            finishEntry();
            break;
        }
        if (m_isFirstInformationEntry) {
            m_isFirstInformationEntry = false;
            m_currentArchiveEntry = new Archive::Entry(this);
            m_currentArchiveEntry->compressedSizeIsSet = false;
        }
        if (line.startsWith(QLatin1String("Path = "))) {
            const QString entryFilename = QDir::fromNativeSeparators(line.mid(7));
            m_currentArchiveEntry->setProperty("fullPath", entryFilename);

        } else if (line.startsWith(QLatin1String("Size = "))) {
            m_currentArchiveEntry->setProperty("size", line.mid(7).trimmed());

        } else if (line.startsWith(QLatin1String("Packed Size = "))) {
            // #236696: 7z files only show a single Packed Size value
            //          corresponding to the whole archive.
            if (m_archiveType != ArchiveType7z) {
                m_currentArchiveEntry->compressedSizeIsSet = true;
                m_currentArchiveEntry->setProperty("compressedSize", line.mid(14).trimmed());
            }

        } else if (line.startsWith(QLatin1String("Modified = "))) {
            const QString dateFormat = QStringLiteral("yyyy-MM-dd hh:mm:ss");
            m_currentArchiveEntry->setProperty("timestamp", QDateTime::fromString(line.mid(11).trimmed().first(dateFormat.length()), dateFormat));

        } else if (line.startsWith(QLatin1String("Folder = "))) {
            const QString isDirectoryStr = line.mid(9).trimmed();
            Q_ASSERT(isDirectoryStr == QLatin1String("+") || isDirectoryStr == QStringLiteral("-"));
            const bool isDirectory = isDirectoryStr.startsWith(QLatin1Char('+'));
            m_currentArchiveEntry->setProperty("isDirectory", isDirectory);
            fixDirectoryFullName();

        } else if (line.startsWith(QLatin1String("Attributes = "))) {
            const QString attributes = line.mid(13).trimmed();
            if (attributes.contains(QLatin1Char('D'))) {
                m_currentArchiveEntry->setProperty("isDirectory", true);
                fixDirectoryFullName();
            }

            if (attributes.contains(QLatin1Char('_'))) {
                // Unix attributes
                m_currentArchiveEntry->setProperty("permissions", attributes.mid(attributes.indexOf(QLatin1Char(' ')) + 1));
            } else {
                // FAT attributes
                m_currentArchiveEntry->setProperty("permissions", attributes);
            }

        } else if (line.startsWith(QLatin1String("CRC = "))) {
            m_currentArchiveEntry->setProperty("CRC", line.mid(6).trimmed());

        } else if (line.startsWith(QLatin1String("Method = "))) {
            m_currentArchiveEntry->setProperty("method", line.mid(9).trimmed());

            // For zip archives we need to check method for each entry.
            if (m_archiveType == ArchiveTypeZip) {
                QStringList methods = line.section(QLatin1Char('='), 1).trimmed().split(QLatin1Char(' '), Qt::SkipEmptyParts);
                handleMethods(methods);
            }

        } else if (line.startsWith(QLatin1String("Encrypted = ")) && line.size() >= 13) {
            m_currentArchiveEntry->setProperty("isPasswordProtected", line.at(12) == QLatin1Char('+'));

        }
        break;
    }

    return true;
}

void CliPlugin::finishEntry()
{
    if (m_isFirstInformationEntry) {
        return;
    }
    m_isFirstInformationEntry = true;
    Archive::Entry *e = m_currentArchiveEntry;
    m_currentArchiveEntry = nullptr;
    if (e->fullPath().isEmpty()) {
        delete e;
        return;
    }
    // In a solid archive the first file is the quickest to reach, otherwise the smallest.
    const qulonglong size = e->property("size").toULongLong();
    if (e->property("isPasswordProtected").toBool() && !e->isDir() && size > 0 && (m_probeFile.isEmpty() || (!m_solid && size < m_probeSize))) {
        m_probeFile = e->fullPath();
        m_probeSize = size;
    }
    Q_EMIT entry(e);
}

bool CliPlugin::passwordWorks(const QString &password) const
{
    // Names hidden: listing already needs the password. Otherwise unpack the
    // start of one file into nothing. The password goes in through stdin, so it
    // does not show up in the process list.
    QStringList args;
    const bool listed = !m_probeFile.isEmpty();
    if (listed) {
        args = {QStringLiteral("x"), QStringLiteral("-so"), QStringLiteral("-spd"), QStringLiteral("-bd"), QStringLiteral("--"), filename(), m_probeFile};
    } else {
        args = {QStringLiteral("l"), QStringLiteral("-bd"), QStringLiteral("--"), filename()};
    }

    QProcess p;
    QEventLoop loop;
    p.setStandardErrorFile(QProcess::nullDevice());
    qint64 seen = 0;
    bool enough = false;
    connect(&p, &QProcess::readyReadStandardOutput, &loop, [&]() {
        seen += p.readAllStandardOutput().size();
        // With a wrong password it fails right at the start; no need to unpack a huge file.
        if (listed && seen > 8 * 1024 * 1024 && !enough) {
            enough = true;
            p.kill();
        }
    });
    connect(&p, &QProcess::finished, &loop, &QEventLoop::quit);
    connect(&p, &QProcess::errorOccurred, &loop, &QEventLoop::quit);
    p.start(QStringLiteral("7z"), args);
    p.write(password.toLocal8Bit() + '\n');
    p.closeWriteChannel();
    if (p.state() != QProcess::NotRunning) {
        loop.exec(QEventLoop::ExcludeUserInputEvents);
    }
    return enough || (p.exitStatus() == QProcess::NormalExit && p.exitCode() == 0);
}

bool CliPlugin::askForWorkingPassword()
{
    bool again = false;
    while (true) {
        PasswordNeededQuery query(filename(), again);
        query.execute();
        if (query.responseCancelled()) {
            return false;
        }
        if (passwordWorks(query.password())) {
            setPassword(query.password());
            return true;
        }
        again = true;
    }
}

bool CliPlugin::extractFiles(const QList<Archive::Entry *> &files, const QString &destinationDirectory, const ExtractionOptions &options)
{
    m_firstError.clear();
    if (options.encryptedArchiveHint() && password().isEmpty() && !askForWorkingPassword()) {
        Q_EMIT cancelled();
        Q_EMIT finished(false);
        return false;
    }
    return CliInterface::extractFiles(files, destinationDirectory, options);
}

bool CliPlugin::addFiles(const QList<Archive::Entry *> &files,
                         const Archive::Entry *destination,
                         const CompressionOptions &options,
                         uint numberOfEntriesToAdd)
{
    // Ark's slider goes from 0 to 9, zstd from 1 to 22 and Brotli to 11.
    QString level = QStringLiteral("$CompressionLevel");
    const int l = qBound(0, options.compressionLevel(), 9);
    if (options.compressionMethod() == QLatin1String("ZSTD")) {
        static const int zstd[] = {1, 1, 3, 5, 7, 9, 12, 15, 19, 22};
        level = QString::number(zstd[l]);
    } else if (options.compressionMethod() == QLatin1String("BROTLI") && l == 9) {
        level = QStringLiteral("11");
    } else if (options.compressionMethod() == QLatin1String("LZ4") && l == 9) {
        level = QStringLiteral("12");
    }
    m_cliProps->setProperty("compressionLevelSwitch", QString(QStringLiteral("-mx=") + level));
    return CliInterface::addFiles(files, destination, options, numberOfEntriesToAdd);
}

bool CliPlugin::hasBatchExtractionProgress() const
{
    return true;
}

void CliPlugin::readStdout(bool handleAll)
{
    if (m_process && !m_abortingOperation) {
        static const QRegularExpression rxPercent(QStringLiteral("(?:^|[\\x08\\r\\n]) {0,2}(\\d{1,3})%"));
        const QString text = QString::fromLatin1(m_process->peek(m_process->bytesAvailable()));
        int percent = -1;
        for (auto it = rxPercent.globalMatch(text); it.hasNext();) {
            percent = it.next().captured(1).toInt();
        }
        if (percent >= 0 && percent <= 100) {
            Q_EMIT progress(percent / 100.0);
        }
    }
    CliInterface::readStdout(handleAll);
}

bool CliPlugin::handleLine(const QString &rawLine)
{
    const QString line = asShown(rawLine);
    if ((m_operationMode == Extract || m_operationMode == List) && isPasswordPrompt(line)) {
        if (!askForWorkingPassword()) {
            Q_EMIT cancelled();
            return false;
        }
        m_process->pty()->write(password().toLocal8Bit() + '\n');
        return true;
    }
    return CliInterface::handleLine(line);
}

bool CliPlugin::readExtractLine(const QString &line)
{
    // 7z carries on with the other files after an error and sums up at the end.
    if (line.startsWith(QLatin1String("ERROR: ")) && m_firstError.isEmpty()) {
        m_firstError = line.mid(7).trimmed();
    } else if (line.startsWith(QLatin1String("Archives with Errors:")) || line.startsWith(QLatin1String("Can't open as archive:"))) {
        QString message = i18n("Extraction failed due to one or more corrupt files. Any extracted files may be damaged.");
        if (!m_firstError.isEmpty()) {
            message += QLatin1Char('\n') + m_firstError;
        }
        Q_EMIT error(message);
    }
    return true;
}

bool CliPlugin::readDeleteLine(const QString &line)
{
    if (line.startsWith(QLatin1String("Error: ")) && line.endsWith(QLatin1String(" is not supported archive"))) {
        Q_EMIT error(i18n("Delete operation failed. Try upgrading 7z or disabling the 7z plugin in the configuration dialog."));
        return false;
    }

    return true;
}

void CliPlugin::handleMethods(const QStringList &methods)
{
    for (const QString &method : methods) {
        static const QRegularExpression rxEncMethod(QStringLiteral("^(7zAES|AES-128|AES-192|AES-256|ZipCrypto)$"));
        if (rxEncMethod.match(method).hasMatch()) {
            static const QRegularExpression rxAESMethods(QStringLiteral("^(AES-128|AES-192|AES-256)$"));
            if (rxAESMethods.match(method).hasMatch()) {
                // Remove dash for AES methods.
                Q_EMIT encryptionMethodFound(QString(method).remove(QLatin1Char('-')));
            } else {
                Q_EMIT encryptionMethodFound(method);
            }
            continue;
        }

        // LZMA methods are output with some trailing numbers by 7z representing dictionary/block sizes.
        // We are not interested in these, so remove them.
        if (method.startsWith(QLatin1String("LZMA2"))) {
            Q_EMIT compressionMethodFound(method.left(5));
        } else if (method.startsWith(QLatin1String("LZMA"))) {
            Q_EMIT compressionMethodFound(method.left(4));
        } else if (method == QLatin1String("xz")) {
            Q_EMIT compressionMethodFound(method.toUpper());
        } else {
            Q_EMIT compressionMethodFound(method);
        }
    }
}

bool CliPlugin::isPasswordPrompt(const QString &line)
{
    return asShown(line).startsWith(QLatin1String("Enter password"));
}

bool CliPlugin::isWrongPasswordMsg(const QString &line)
{
    // Only 7z's own messages, not a file that happens to have this in its name.
    const QString shown = asShown(line);
    return shown.startsWith(QLatin1String("Cannot open encrypted archive. Wrong password"))
        || shown.startsWith(QLatin1String("ERROR: Wrong password :")) || shown.startsWith(QLatin1String("ERROR: Data Error in encrypted file. Wrong password"))
        || shown.startsWith(QLatin1String("ERROR: CRC Failed in encrypted file. Wrong password"));
}

bool CliPlugin::isCorruptArchiveMsg(const QString &line)
{
    return (line == QLatin1String("Unexpected end of archive") || line == QLatin1String("Headers Error"));
}

bool CliPlugin::isDiskFullMsg(const QString &line)
{
    return line.contains(QLatin1String("No space left on device"));
}

bool CliPlugin::isFileExistsMsg(const QString &rawLine)
{
    const QString line = asShown(rawLine);
    return (line == QLatin1String("(Y)es / (N)o / (A)lways / (S)kip all / A(u)to rename all / (Q)uit? ")
            || line == QLatin1String("? (Y)es / (N)o / (A)lways / (S)kip all / A(u)to rename all / (Q)uit? "));
}

bool CliPlugin::isFileExistsFileName(const QString &line)
{
    return (line.startsWith(QLatin1String("file ./")) || line.startsWith(QLatin1String("  Path:     ./")));
}

#include "moc_cliplugin.cpp"
