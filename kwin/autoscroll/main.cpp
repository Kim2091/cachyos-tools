/*
    Plugin entry point (same pattern as KWin's built-in mousekeys plugin).
    SPDX-License-Identifier: GPL-2.0-or-later
*/
#include <main.h>
#include <plugin.h>

#include "autoscroll.h"

class KWIN_EXPORT AutoscrollFactory : public KWin::PluginFactory
{
    Q_OBJECT
    Q_PLUGIN_METADATA(IID PluginFactory_iid FILE "metadata.json")
    Q_INTERFACES(KWin::PluginFactory)

public:
    std::unique_ptr<KWin::Plugin> create() const override
    {
        return std::make_unique<AutoscrollFilter>();
    }
};

#include "main.moc"
