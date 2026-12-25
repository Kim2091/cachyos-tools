// arkprobe: opens and unpacks an archive through Ark's own library, typing the
// given passwords into Ark's real password dialog. Prints one result line.
//   arkprobe open|batch ARCHIVE DESTDIR [PASSWORD...]
#include "archive_kerfuffle.h"
#include "archiveentry.h"
#include "jobs.h"
#include "options.h"
#include "pluginmanager.h"
#include "queries.h"
#include <KPasswordDialog>
#include <QAbstractButton>
#include <QApplication>
#include <QDir>
#include <QLabel>
#include <QMessageBox>
#include <QTextStream>
#include <QTimer>
using namespace Kerfuffle;
int main(int argc, char **argv)
{
    QApplication app(argc, argv);
    app.setApplicationName(QStringLiteral("ark"));
    app.setQuitOnLastWindowClosed(false);
    const QStringList a = app.arguments();
    const QString mode = a.at(1), file = a.at(2), dest = a.at(3);
    QStringList pw = a.mid(4);
    int asked = 0;
    QStringList other;
    QTimer t;
    QObject::connect(&t, &QTimer::timeout, [&] {
        const auto tops = QApplication::topLevelWidgets();
        for (QWidget *w : tops) {
            auto *d = qobject_cast<QDialog *>(w);
            if (!d || !d->isVisible()) continue;
            if (auto *p = qobject_cast<KPasswordDialog *>(d)) {
                ++asked;
                if (pw.isEmpty()) { p->reject(); return; }
                p->setPassword(pw.takeFirst());
                p->accept();
                return;
            }
            // "File already exists": press Overwrite, like a user would.
            bool pressed = false;
            for (auto *b : d->findChildren<QAbstractButton *>()) {
                if (!pressed && b->isVisible() && b->text().remove(QLatin1Char('&')).startsWith(QLatin1String("Overwrite"))) { pressed = true; other << QStringLiteral("overwrite"); b->click(); }
            }
            if (pressed) return;
            QString s;
            for (auto *l : d->findChildren<QLabel *>()) if (!l->text().isEmpty()) s += l->text() + QLatin1Char(' ');
            other << s.simplified().left(140);
            d->reject();
            return;
        }
    });
    t.start(30);
    QTimer::singleShot(12000, [&] { QTextStream(stdout) << "HANGS (no result after 12 s), password asked " << asked << "x\n"; fflush(stdout); _exit(3); });
    QTextStream out(stdout);
    auto err = [](KJob *j) { return j->error() ? (j->errorString().isEmpty() ? QStringLiteral("error %1").arg(j->error()) : j->errorString().simplified()) : QString(); };
    // Same as ArchiveModel::slotUserQuery and BatchExtract::slotUserQuery in Ark.
    auto answer = [&app](Job *j) { QObject::connect(j, &Job::userQuery, &app, [](Query *q) { q->execute(); }); };
    QString e;
    if (mode == QLatin1String("batch")) {
        auto *j = Archive::batchExtract(file, dest, false, true);
        QObject::connect(j, &BatchExtractJob::userQuery, &app, [](Query *q) { q->execute(); });
        j->setAutoDelete(false); j->exec(); e = err(j);
    } else if (mode.startsWith(QLatin1String("create:")) || mode.startsWith(QLatin1String("add:"))) {
        // create:METHOD:LEVEL ARCHIVE FOLDER_WITH_FILES NAME [PASSWORD]; add: puts NAME into an existing archive
        const QStringList m = mode.split(QLatin1Char(':'));
        const QString pass = a.value(5);
        CompressionOptions o; o.setCompressionMethod(m.at(1)); o.setCompressionLevel(m.at(2).toInt()); o.setGlobalWorkDir(dest);
        if (!pass.isEmpty()) o.setEncryptionMethod(QStringLiteral("AES256"));
        QDir::setCurrent(dest);
        QList<Archive::Entry *> entries{new Archive::Entry(&app, a.at(4))};
        pw.clear();
        KJob *j = nullptr;
        if (m.at(0) == QLatin1String("add")) {
            auto *l = Archive::load(file); l->setAutoDelete(false); l->exec();
            j = l->archive()->addFiles(entries, nullptr, o);
        } else {
            auto *c = Archive::create(file, QStringLiteral("application/x-7z-compressed"), entries, o);
            if (!pass.isEmpty()) c->enableEncryption(pass, true);
            j = c;
        }
        j->setAutoDelete(false); j->exec(); e = err(j);
    } else {
        auto *l = Archive::load(file);
        answer(l);
        l->setAutoDelete(false); l->exec(); e = err(l);
        l->disconnect(&app); // Ark deletes the finished job; kept alive it would answer every question twice
        if (e.isEmpty()) {
            ExtractionOptions o; o.setPreservePaths(true);
            QList<Archive::Entry *> some;
            if (mode.startsWith(QLatin1String("one:"))) some << new Archive::Entry(&app, mode.mid(4));
            auto *x = l->archive()->extractFiles(some, dest, o);
            answer(x);
            x->setAutoDelete(false); x->exec(); e = err(x);
            if (!e.isEmpty()) e.prepend(QStringLiteral("unpacking: "));
        } else e.prepend(QStringLiteral("opening: "));
    }
    out << "asked " << asked << "x" << (e.isEmpty() ? QStringLiteral(", no error") : QStringLiteral(", ERROR \"") + e + QLatin1Char('"'));
    if (!other.isEmpty()) out << ", other dialog: " << other.join(QStringLiteral(" | "));
    out << "\n"; out.flush();
    _exit(e.isEmpty() ? 0 : 1);
}
