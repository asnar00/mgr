#!/bin/bash
# Minutes when macOS re-indexed Settings, Siri and Spotlight in a big burst: the likely cause of
# 67 short gaps in the sound going out to Dante at 19:40:48 on 2026-12-17 (11,710 lines that
# minute; under 2,000 in an ordinary one). Reads the system log in the background class.
#   bursts.sh "2026-12-17 19:53:00" "2026-12-17 23:52:00" [LINES]   minutes with over LINES (2500)
P='process IN {"Siri","systemsettingsagent","spotlightknowledged.updater","SetStoreUpdateService","BiomeAgent","SiriSetupSettingsIntents","PlaceholderSettingsSearchTermsIntents","SettingsSearchReindexService"}'
taskpolicy -b /usr/bin/log show --info --start "$1" --end "$2" --style compact --predicate "$P" 2>/dev/null |
  grep '^20' | cut -c1-16 | sort | uniq -c | awk -v n="${3:-2500}" '$1 > n { print $2, $3, $1 " lines"; k++ } END { print k + 0, "bursts" }'
