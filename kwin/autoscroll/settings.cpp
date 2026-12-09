/*
    Settings window for the KWin autoscroll plugin.
    Writes the [Autoscroll] group of kwinrc; the plugin applies changes instantly.

    SPDX-License-Identifier: GPL-2.0-or-later
*/
#include <KConfig>
#include <KConfigGroup>
#include <KSharedConfig>

#include <QApplication>
#include <QCheckBox>
#include <QComboBox>
#include <QDBusConnection>
#include <QDBusMessage>
#include <QDBusPendingCallWatcher>
#include <QDBusPendingReply>
#include <QDialogButtonBox>
#include <QFormLayout>
#include <QGroupBox>
#include <QHBoxLayout>
#include <QLabel>
#include <QLineEdit>
#include <QListWidget>
#include <QPushButton>
#include <QSlider>
#include <QSpinBox>
#include <QTimer>
#include <QVBoxLayout>
#include <QWidget>

static const QStringList DefaultExcluded = {
    QStringLiteral("firefox"), QStringLiteral("org.mozilla.firefox"),
    QStringLiteral("librewolf"), QStringLiteral("io.gitlab.librewolf-community"),
    QStringLiteral("plasmashell"), QStringLiteral("org.kde.plasmashell"),
    QStringLiteral("krunner"), QStringLiteral("org.kde.krunner"),
};

class SettingsWindow : public QWidget
{
public:
    SettingsWindow()
        : m_config(KSharedConfig::openConfig(QStringLiteral("kwinrc")))
        , m_group(m_config, QStringLiteral("Autoscroll"))
    {
        setWindowTitle(QStringLiteral("Autoscroll Settings"));
        setWindowIcon(QIcon::fromTheme(QStringLiteral("kwin-autoscroll-settings"), QIcon::fromTheme(QStringLiteral("input-mouse"))));

        auto *layout = new QVBoxLayout(this);

        m_enabled = new QCheckBox(QStringLiteral("Enable middle-click autoscroll"));
        layout->addWidget(m_enabled);

        auto *behaviour = new QGroupBox(QStringLiteral("Behaviour"));
        auto *form = new QFormLayout(behaviour);

        m_mode = new QComboBox;
        m_mode->addItem(QStringLiteral("Smart: middle-click still works"), QStringLiteral("smart"));
        m_mode->addItem(QStringLiteral("Click to toggle (exactly like Firefox)"), QStringLiteral("click"));
        form->addRow(QStringLiteral("Mode:"), m_mode);

        m_modeHelp = new QLabel;
        m_modeHelp->setWordWrap(true);
        m_modeHelp->setEnabled(false); // greyed-out help text
        form->addRow(QString(), m_modeHelp);

        m_longPress = new QSpinBox;
        m_longPress->setRange(100, 2000);
        m_longPress->setSingleStep(50);
        m_longPress->setSuffix(QStringLiteral(" ms"));
        form->addRow(QStringLiteral("Hold time to lock on:"), m_longPress);

        auto *speedRow = new QHBoxLayout;
        m_speed = new QSlider(Qt::Horizontal);
        m_speed->setRange(25, 400); // percent
        m_speed->setPageStep(25);
        m_speedLabel = new QLabel;
        m_speedLabel->setMinimumWidth(48);
        speedRow->addWidget(m_speed);
        speedRow->addWidget(m_speedLabel);
        form->addRow(QStringLiteral("Speed:"), speedRow);

        layout->addWidget(behaviour);

        auto *excludeBox = new QGroupBox(QStringLiteral("Apps that keep their normal middle-click"));
        auto *excludeLayout = new QVBoxLayout(excludeBox);
        auto *excludeHelp = new QLabel(QStringLiteral(
            "Autoscroll never starts in these apps. Firefox and LibreWolf are here because they have their own autoscroll."
            " Fullscreen windows and games that lock the mouse are always skipped."));
        excludeHelp->setWordWrap(true);
        excludeHelp->setEnabled(false);
        excludeLayout->addWidget(excludeHelp);

        m_list = new QListWidget;
        m_list->setSelectionMode(QAbstractItemView::ExtendedSelection);
        excludeLayout->addWidget(m_list);

        auto *addRow = new QHBoxLayout;
        m_addEdit = new QLineEdit;
        m_addEdit->setPlaceholderText(QStringLiteral("App ID, e.g. org.kde.dolphin"));
        auto *addButton = new QPushButton(QIcon::fromTheme(QStringLiteral("list-add")), QStringLiteral("Add"));
        auto *pickButton = new QPushButton(QIcon::fromTheme(QStringLiteral("crosshairs")), QStringLiteral("Pick a window…"));
        pickButton->setToolTip(QStringLiteral("Click on any window to add its app to the list"));
        addRow->addWidget(m_addEdit);
        addRow->addWidget(addButton);
        addRow->addWidget(pickButton);
        excludeLayout->addLayout(addRow);

        auto *listButtons = new QHBoxLayout;
        auto *removeButton = new QPushButton(QIcon::fromTheme(QStringLiteral("list-remove")), QStringLiteral("Remove selected"));
        auto *resetButton = new QPushButton(QIcon::fromTheme(QStringLiteral("edit-reset")), QStringLiteral("Reset list to defaults"));
        listButtons->addWidget(removeButton);
        listButtons->addStretch();
        listButtons->addWidget(resetButton);
        excludeLayout->addLayout(listButtons);

        layout->addWidget(excludeBox, 1);

        m_status = new QLabel;
        m_status->setEnabled(false);
        auto *buttons = new QDialogButtonBox(QDialogButtonBox::Close);
        auto *bottom = new QHBoxLayout;
        bottom->addWidget(m_status, 1);
        bottom->addWidget(buttons);
        layout->addLayout(bottom);

        load();

        connect(m_enabled, &QCheckBox::toggled, this, [this] { save(); });
        connect(m_mode, &QComboBox::currentIndexChanged, this, [this] { save(); });
        connect(m_longPress, &QSpinBox::valueChanged, this, [this] { save(); });
        connect(m_speed, &QSlider::valueChanged, this, [this] { save(); });
        connect(addButton, &QPushButton::clicked, this, [this] { addApp(m_addEdit->text()); });
        connect(m_addEdit, &QLineEdit::returnPressed, this, [this] { addApp(m_addEdit->text()); });
        connect(pickButton, &QPushButton::clicked, this, &SettingsWindow::pickWindow);
        connect(removeButton, &QPushButton::clicked, this, [this] {
            qDeleteAll(m_list->selectedItems());
            save();
        });
        connect(resetButton, &QPushButton::clicked, this, [this] {
            m_list->clear();
            m_list->addItems(DefaultExcluded);
            save();
        });
        connect(buttons, &QDialogButtonBox::rejected, this, &QWidget::close);

        resize(520, 560);
    }

private:
    void load()
    {
        m_loading = true;
        m_enabled->setChecked(m_group.readEntry("Enabled", true));
        m_mode->setCurrentIndex(m_group.readEntry("Mode", QStringLiteral("smart")) == QLatin1String("click") ? 1 : 0);
        m_longPress->setValue(m_group.readEntry("LongPressMs", 300));
        m_speed->setValue(qRound(m_group.readEntry("Speed", 1.0) * 100));
        m_list->clear();
        m_list->addItems(m_group.readEntry("ExcludedApps", DefaultExcluded));
        m_loading = false;
        updateUi();
    }

    void save()
    {
        updateUi();
        if (m_loading) {
            return;
        }
        QStringList apps;
        for (int i = 0; i < m_list->count(); ++i) {
            apps << m_list->item(i)->text();
        }
        const auto flags = KConfig::Notify; // tells the running plugin to reload
        m_group.writeEntry("Enabled", m_enabled->isChecked(), flags);
        m_group.writeEntry("Mode", m_mode->currentData().toString(), flags);
        m_group.writeEntry("LongPressMs", m_longPress->value(), flags);
        m_group.writeEntry("Speed", m_speed->value() / 100.0, flags);
        m_group.writeEntry("ExcludedApps", apps, flags);
        m_config->sync();
        m_status->setText(QStringLiteral("Saved — applies immediately"));
    }

    void updateUi()
    {
        const bool on = m_enabled->isChecked();
        const bool smart = m_mode->currentIndex() == 0;
        m_mode->setEnabled(on);
        m_longPress->setEnabled(on && smart);
        m_speed->setEnabled(on);
        m_speedLabel->setText(QStringLiteral("%1×").arg(m_speed->value() / 100.0, 0, 'f', 2));
        m_modeHelp->setText(smart
            ? QStringLiteral("Quick middle-click: works as normal (close tabs, open links, paste).\n"
                             "Middle-press and drag: scrolls while held.\n"
                             "Middle-press and hold still, then release: autoscroll stays on until you click.")
            : QStringLiteral("Middle-click: autoscroll stays on until you click.\n"
                             "Middle-press and drag: scrolls while held.\n"
                             "Middle-click no longer reaches apps (except those listed below)."));
    }

    void addApp(const QString &text)
    {
        const QString app = text.trimmed();
        if (app.isEmpty()) {
            return;
        }
        if (m_list->findItems(app, Qt::MatchFixedString).isEmpty()) {
            m_list->addItem(app);
            save();
        }
        m_addEdit->clear();
    }

    void pickWindow()
    {
        // KWin's interactive window picker (same one used by Window Rules).
        m_status->setText(QStringLiteral("Click on a window to add its app… (Esc to cancel)"));
        QDBusMessage msg = QDBusMessage::createMethodCall(QStringLiteral("org.kde.KWin"), QStringLiteral("/KWin"),
                                                          QStringLiteral("org.kde.KWin"), QStringLiteral("queryWindowInfo"));
        auto *watcher = new QDBusPendingCallWatcher(QDBusConnection::sessionBus().asyncCall(msg, 5 * 60 * 1000), this);
        connect(watcher, &QDBusPendingCallWatcher::finished, this, [this](QDBusPendingCallWatcher *w) {
            QDBusPendingReply<QVariantMap> reply = *w;
            w->deleteLater();
            if (reply.isError()) {
                m_status->setText(QStringLiteral("No window picked"));
                return;
            }
            const QString app = reply.value().value(QStringLiteral("resourceClass")).toString();
            if (app.isEmpty()) {
                m_status->setText(QStringLiteral("That window has no app ID"));
                return;
            }
            addApp(app);
            m_status->setText(QStringLiteral("Added %1").arg(app));
        });
    }

    KSharedConfig::Ptr m_config;
    KConfigGroup m_group;
    bool m_loading = false;
    QCheckBox *m_enabled;
    QComboBox *m_mode;
    QLabel *m_modeHelp;
    QSpinBox *m_longPress;
    QSlider *m_speed;
    QLabel *m_speedLabel;
    QListWidget *m_list;
    QLineEdit *m_addEdit;
    QLabel *m_status;
};

int main(int argc, char **argv)
{
    QApplication app(argc, argv);
    QApplication::setDesktopFileName(QStringLiteral("kwin-autoscroll-settings"));
    SettingsWindow window;
    window.show();

    // Testing aid: --screenshot <file.png> renders the window to an image and exits.
    const int shot = QApplication::arguments().indexOf(QStringLiteral("--screenshot"));
    if (shot > 0 && shot + 1 < QApplication::arguments().size()) {
        const QString file = QApplication::arguments().at(shot + 1);
        QTimer::singleShot(500, &window, [&window, file] {
            window.grab().save(file);
            QApplication::quit();
        });
    }
    return app.exec();
}
