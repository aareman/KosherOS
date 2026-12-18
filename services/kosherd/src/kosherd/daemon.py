"""kosherd — the privileged management daemon.

Runs as root, owns org.kosherlinux.Daemon1 on the system bus. Every method is
gated by polkit (see auth.py); filter-weakening methods additionally require
the guardian password when guardian mode is enabled. The daemon is the ONLY
writer of enforcement state — admin app, kosherctl, and the future portal sync
agent are all just D-Bus clients of it.
"""

from __future__ import annotations

import copy
import errno
import ipaddress
import json
import logging
import re
import subprocess
import sys
import threading
from pathlib import Path

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib

from . import (BUS_NAME, OBJECT_PATH, access, appaccess, appkinds, apps, auth,
               keyboard, onepassword, policy as policy_mod, syncthing, urlrules, ytsearch,
               nft)
from .apply import apply_policy
from .apps import AppError
from .guardian import SHARED, AccountPassword, Guardian, GuardianError, approvers
from .policy import INSPECTED_MODES, PROXIED_MODES, MODES, Policy, PolicyError, UserPolicy
from .session import SessionStore
from .testvm import TestVmError

# A machine name for the SSH list: labels of letters, digits and hyphens,
# with at least one dot (a short name has nothing to resolve it here).
SSH_NAME_RE = re.compile(r"(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
                         r"(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+")
from . import timelimits, wifiportal
from .timekeeper import TICK_SECONDS, Session, Timekeeper

log = logging.getLogger("kosherd")

# How often the daemon refreshes its copy of the store's app list, and how
# soon it tries again while it has none: the first fetch at boot usually
# runs before the network is up, and a store that stays empty for six
# hours because of that is a store that looks broken.
APP_INDEX_REFRESH_SECONDS = 6 * 3600
APP_INDEX_RETRY_SECONDS = 120
USAGE_FOLD_SECONDS = 300

INTROSPECTION_XML = """
<node>
  <interface name="org.kosherlinux.Daemon1.Profiles">
    <method name="GetPolicy">
      <arg direction="out" type="s" name="policy_json"/>
    </method>
    <method name="SetFilterMode">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="s" name="mode"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="SetWhitelist">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="as" name="domains"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="ListWhitelistBundles">
      <arg direction="out" type="s" name="bundles_json"/>
    </method>
    <method name="SetWhitelistBundles">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="as" name="bundles"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="SetBlockedCategories">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="as" name="categories"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="GetListEdits">
      <arg direction="in" type="s" name="list_name"/>
      <arg direction="out" type="s" name="edits_json"/>
    </method>
    <method name="EditList">
      <arg direction="in" type="s" name="list_name"/>
      <arg direction="in" type="s" name="add_json"/>
      <arg direction="in" type="as" name="remove"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="FilterStatus">
      <arg direction="out" type="s" name="status_json"/>
    </method>
    <method name="GetMySettings">
      <arg direction="out" type="s" name="settings_json"/>
    </method>
    <method name="ListRequests">
      <arg direction="out" type="s" name="requests_json"/>
    </method>
    <method name="ApproveRequest">
      <arg direction="in" type="s" name="request_id"/>
      <arg direction="in" type="b" name="whole_site"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="DismissRequest">
      <arg direction="in" type="s" name="request_id"/>
    </method>
    <method name="AllowUrl">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="s" name="url"/>
      <arg direction="in" type="b" name="whole_site"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="BypassUrl">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="s" name="url"/>
      <arg direction="in" type="b" name="whole_site"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="GrantUrl">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="s" name="url"/>
      <arg direction="in" type="s" name="level"/>
      <arg direction="in" type="s" name="scope"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="ListActivity">
      <arg direction="in" type="i" name="since"/>
      <arg direction="in" type="i" name="uid"/>
      <arg direction="out" type="s" name="events_json"/>
    </method>
    <method name="ActivitySummary">
      <arg direction="out" type="s" name="summary_json"/>
    </method>
    <method name="Usage">
      <arg direction="out" type="s" name="usage_json"/>
    </method>
    <method name="SetMediaLevel">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="s" name="level"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="SetFilterAI">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="b" name="enabled"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="SetLanguageFilter">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="s" name="setting"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="SetYouTube">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="s" name="settings_json"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="SetCalm">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="s" name="settings_json"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="SearchYouTubeChannels">
      <arg direction="in" type="s" name="query"/>
      <arg direction="out" type="s" name="results_json"/>
    </method>
    <method name="SetUserAdmin">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="b" name="admin"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="SetLayout">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="s" name="layout"/>
    </method>
    <method name="SetCoverStyle">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="s" name="style"/>
    </method>
    <method name="SetAdBlock">
      <arg direction="in" type="b" name="enabled"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="SetAdBlockAllowed">
      <arg direction="in" type="as" name="hosts"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="GetMyLayout">
      <arg direction="out" type="s" name="layout"/>
    </method>
    <method name="SetMyLayout">
      <arg direction="in" type="s" name="layout"/>
    </method>
    <method name="GetMyCompositor">
      <arg direction="out" type="s" name="compositor"/>
    </method>
    <method name="SetMyCompositor">
      <arg direction="in" type="s" name="compositor"/>
    </method>
    <method name="SetMyKeyboard">
      <arg direction="in" type="a{ss}" name="files"/>
    </method>
    <method name="SetMyAppKeys">
      <arg direction="in" type="as" name="bindings"/>
    </method>
    <method name="SetKeydEnabled">
      <arg direction="in" type="b" name="enabled"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="SetTimeLimits">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="s" name="settings_json"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="GetTimeUsage">
      <arg direction="out" type="s" name="usage_json"/>
    </method>
    <method name="SetDeveloperTools">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="b" name="enabled"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="SetSshIn">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="b" name="enabled"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="SetTestVms">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="b" name="enabled"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="SetBuildSources">
      <arg direction="in" type="as" name="hosts"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="SetBootMenuPassword">
      <arg direction="in" type="s" name="password"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="BootMenuProtected">
      <arg direction="out" type="b" name="protected"/>
    </method>
    <method name="SetNetworkAccess">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="b" name="video_calls"/>
      <arg direction="in" type="s" name="extra_ports_json"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="SetLanHosts">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="as" name="hosts"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="SetSsh">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="b" name="anywhere"/>
      <arg direction="in" type="s" name="hosts_json"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="ApplyProfile">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="s" name="profile"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="ListProfiles">
      <arg direction="out" type="s" name="profiles_json"/>
    </method>
    <method name="SaveProfile">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="s" name="label"/>
      <arg direction="in" type="s" name="description"/>
      <arg direction="in" type="s" name="guardian_password"/>
      <arg direction="out" type="s" name="key"/>
    </method>
    <method name="DeleteProfile">
      <arg direction="in" type="s" name="key"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="ListCategories">
      <arg direction="out" type="s" name="categories_json"/>
    </method>
    <method name="SetUrlRules">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="s" name="rules_json"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="CreateUser">
      <arg direction="in" type="s" name="username"/>
      <arg direction="in" type="s" name="full_name"/>
      <arg direction="in" type="s" name="mode"/>
      <arg direction="out" type="i" name="uid"/>
    </method>
    <method name="SetGuestConfig">
      <arg direction="in" type="b" name="enabled"/>
      <arg direction="in" type="s" name="mode"/>
      <arg direction="in" type="as" name="whitelist"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="AdoptUser">
      <arg direction="in" type="s" name="username"/>
      <arg direction="in" type="s" name="mode"/>
      <arg direction="out" type="i" name="uid"/>
    </method>
    <method name="RemoveUser">
      <arg direction="in" type="i" name="uid"/>
    </method>
    <method name="ResetPassword">
      <arg direction="in" type="i" name="uid"/>
    </method>
    <signal name="PolicyChanged">
      <arg type="i" name="revision"/>
    </signal>
    <signal name="TimeWarning">
      <arg type="i" name="uid"/>
      <arg type="i" name="minutes_left"/>
      <arg type="s" name="reason"/>
    </signal>
  </interface>
  <interface name="org.kosherlinux.Daemon1.Apps">
    <method name="ListCatalog">
      <arg direction="out" type="s" name="catalog_json"/>
    </method>
    <method name="ListStoreApps">
      <arg direction="out" type="s" name="store_json"/>
    </method>
    <method name="SetUserAppAccess">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="s" name="access"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="SetUserBlockedAppKinds">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="as" name="kinds"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="SetUserBlockedApps">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="as" name="refs"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="SetUserAppApproval">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="s" name="ref"/>
      <arg direction="in" type="b" name="approved"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="SetSyncthingLan">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="b" name="enabled"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="SetSyncthingEnabled">
      <arg direction="in" type="b" name="enabled"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="ListInstalled">
      <arg direction="out" type="as" name="refs"/>
    </method>
    <method name="ListInstalledDetails">
      <arg direction="out" type="s" name="details_json"/>
    </method>
    <method name="ListMyInstalledDetails">
      <arg direction="out" type="s" name="details_json"/>
    </method>
    <method name="SetUserApps">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="as" name="refs"/>
    </method>
    <method name="InstallApp">
      <arg direction="in" type="s" name="ref"/>
    </method>
    <method name="InstallAppFor">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="s" name="ref"/>
    </method>
    <method name="RemoveApp">
      <arg direction="in" type="s" name="ref"/>
    </method>
    <method name="SetUserCanInstall">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="b" name="can_install"/>
    </method>
    <method name="SearchApps">
      <arg direction="in" type="s" name="query"/>
      <arg direction="out" type="s" name="results_json"/>
    </method>
    <method name="ApproveApp">
      <arg direction="in" type="s" name="ref"/>
      <arg direction="in" type="s" name="name"/>
      <arg direction="in" type="s" name="summary"/>
    </method>
    <method name="UnapproveApp">
      <arg direction="in" type="s" name="ref"/>
    </method>
    <method name="ListAppUpdates">
      <arg direction="out" type="s" name="updates_json"/>
    </method>
    <method name="CheckAppUpdates">
      <arg direction="out" type="s" name="updates_json"/>
    </method>
    <method name="UpdateApp">
      <arg direction="in" type="s" name="ref"/>
    </method>
    <method name="UpdateAllApps">
      <arg direction="out" type="i" name="queued"/>
    </method>
    <method name="ListUnusedApps">
      <arg direction="out" type="s" name="leftovers_json"/>
    </method>
    <method name="RemoveUnusedApps">
      <arg direction="out" type="s" name="summary_json"/>
    </method>
    <signal name="AppProgress">
      <arg type="s" name="ref"/>
      <arg type="i" name="percent"/>
      <arg type="s" name="status"/>
    </signal>
    <signal name="AppFinished">
      <arg type="s" name="ref"/>
      <arg type="b" name="ok"/>
      <arg type="s" name="error"/>
    </signal>
  </interface>
  <interface name="org.kosherlinux.Daemon1.System">
    <method name="DiskUnlockStatus">
      <arg direction="out" type="s" name="status_json"/>
    </method>
    <method name="EnrollDiskTpm">
      <arg direction="in" type="s" name="disk_password"/>
    </method>
    <method name="CheckUpdate">
      <arg direction="out" type="s" name="status"/>
    </method>
    <method name="FilterLog">
      <arg direction="in" type="i" name="lines"/>
      <arg direction="out" type="s" name="text"/>
    </method>
    <method name="ApplyUpdate"/>
    <method name="ListChannels">
      <arg direction="out" type="s" name="channels_json"/>
    </method>
    <method name="SetChannel">
      <arg direction="in" type="s" name="channel"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="DeploymentStatus">
      <arg direction="out" type="s" name="status_json"/>
    </method>
    <method name="SystemHealth">
      <arg direction="out" type="s" name="health_json"/>
    </method>
    <method name="StartTestVm">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="q" name="ssh_port"/>
      <arg direction="in" type="aq" name="host_ports"/>
      <arg direction="out" type="h" name="network"/>
      <arg direction="out" type="s" name="session_json"/>
    </method>
    <method name="StopTestVm">
      <arg direction="in" type="s" name="session_id"/>
    </method>
    <method name="TestVmStatus">
      <arg direction="out" type="s" name="status_json"/>
    </method>
    <method name="Rollback">
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="TryImage">
      <arg direction="in" type="s" name="what"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="ReturnToKept"/>
    <method name="Reboot"/>
    <method name="SetAutoUpdates">
      <arg direction="in" type="s" name="schedule"/>
      <arg direction="in" type="b" name="notify"/>
    </method>
    <method name="AutoUpdateStatus">
      <arg direction="out" type="s" name="status_json"/>
    </method>
    <method name="RunAutoUpdate">
      <arg direction="in" type="b" name="now"/>
      <arg direction="out" type="s" name="result_json"/>
    </method>
    <method name="SetAutoAppUpdates">
      <arg direction="in" type="s" name="schedule"/>
      <arg direction="in" type="s" name="mode"/>
    </method>
    <method name="AutoAppUpdateStatus">
      <arg direction="out" type="s" name="status_json"/>
    </method>
    <method name="RunAutoAppUpdate">
      <arg direction="in" type="b" name="now"/>
      <arg direction="out" type="s" name="result_json"/>
    </method>
    <method name="PendingAppUpdates">
      <arg direction="out" type="s" name="pending_json"/>
    </method>
    <method name="PendingUpdate">
      <arg direction="out" type="s" name="pending_json"/>
    </method>
    <signal name="UpdateReady">
      <arg type="s" name="version"/>
      <arg type="s" name="digest"/>
      <arg type="b" name="announce"/>
    </signal>
    <signal name="UpdateProgress">
      <arg type="i" name="percent"/>
      <arg type="s" name="status"/>
    </signal>
    <signal name="UpdateFinished">
      <arg type="b" name="ok"/>
      <arg type="s" name="error"/>
    </signal>
  </interface>
  <interface name="org.kosherlinux.Daemon1.Network">
    <method name="WifiSignIn">
      <arg direction="out" type="s" name="url"/>
    </method>
    <signal name="WifiSignInChanged">
      <arg type="s" name="url"/>
    </signal>
    <method name="SetCaptiveMode">
      <arg direction="in" type="i" name="uid"/>
      <arg direction="in" type="i" name="minutes"/>
    </method>
    <method name="TailscaleStatus">
      <arg direction="out" type="s" name="status_json"/>
    </method>
    <method name="TailscaleSignIn">
      <arg direction="in" type="s" name="guardian_password"/>
      <arg direction="out" type="s" name="login_url"/>
    </method>
    <method name="TailscaleSignOut"/>
    <method name="SetTailscaleEnabled">
      <arg direction="in" type="b" name="enabled"/>
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
  </interface>
  <interface name="org.kosherlinux.Daemon1.Portal">
    <method name="Enrol">
      <arg direction="in" type="s" name="portal_url"/>
      <arg direction="in" type="s" name="code"/>
      <arg direction="in" type="s" name="guardian_password"/>
      <arg direction="out" type="s" name="device_id"/>
    </method>
    <method name="Unenrol">
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
    <method name="SyncNow">
      <arg direction="out" type="b" name="updated"/>
    </method>
    <method name="PortalStatus">
      <arg direction="out" type="s" name="status_json"/>
    </method>
  </interface>
  <interface name="org.kosherlinux.Daemon1.Setup">
    <method name="IsComplete">
      <arg direction="out" type="b" name="complete"/>
    </method>
    <method name="AdminExists">
      <arg direction="out" type="b" name="exists"/>
      <arg direction="out" type="s" name="username"/>
    </method>
    <method name="ExistingAccounts">
      <arg direction="out" type="as" name="usernames"/>
    </method>
    <method name="CreateFirstAdmin">
      <arg direction="in" type="s" name="username"/>
      <arg direction="in" type="s" name="full_name"/>
      <arg direction="in" type="s" name="password"/>
      <arg direction="out" type="i" name="uid"/>
    </method>
    <method name="FinishSetupWithGuardianAccount">
      <arg direction="in" type="s" name="username"/>
      <arg direction="in" type="s" name="full_name"/>
      <arg direction="in" type="s" name="password"/>
      <arg direction="in" type="b" name="two_way"/>
      <arg direction="in" type="s" name="grub_password"/>
    </method>
    <method name="FinishSetup">
      <arg direction="in" type="s" name="guardian_password"/>
      <arg direction="in" type="s" name="grub_password"/>
    </method>
    <method name="SetupDiskTpm">
      <arg direction="in" type="s" name="disk_password"/>
      <arg direction="in" type="b" name="enabled"/>
    </method>
    <method name="DiskSecurity">
      <arg direction="out" type="s" name="status_json"/>
    </method>
    <method name="PrepareDiskRecovery">
      <arg direction="in" type="s" name="disk_password"/>
      <arg direction="out" type="s" name="recovery_key"/>
    </method>
    <method name="ConfirmDiskRecovery">
      <arg direction="in" type="s" name="recovery_key"/>
    </method>
    <method name="NetworkStatus">
      <arg direction="out" type="s" name="status_json"/>
    </method>
    <method name="ListWifi">
      <arg direction="out" type="s" name="networks_json"/>
    </method>
    <method name="ConnectWifi">
      <arg direction="in" type="s" name="ssid"/>
      <arg direction="in" type="s" name="password"/>
    </method>
  </interface>
  <interface name="org.kosherlinux.Daemon1.Session">
    <method name="Unlock"/>
    <method name="Lock"/>
    <method name="Status">
      <arg direction="out" type="b" name="unlocked"/>
      <arg direction="out" type="i" name="seconds_remaining"/>
      <arg direction="out" type="b" name="guardian_satisfied"/>
    </method>
    <method name="VerifyGuardian">
      <arg direction="in" type="s" name="password"/>
    </method>
    <method name="VerifyGuardianAccount">
      <arg direction="in" type="i" name="approver"/>
      <arg direction="in" type="s" name="password"/>
    </method>
    <method name="GuardianNeeded">
      <arg direction="out" type="s" name="needed_json"/>
    </method>
  </interface>
  <interface name="org.kosherlinux.Daemon1.Guardian">
    <method name="IsEnabled">
      <arg direction="out" type="b" name="enabled"/>
    </method>
    <method name="SetGuardianPassword">
      <arg direction="in" type="s" name="old_password"/>
      <arg direction="in" type="s" name="new_password"/>
    </method>
    <method name="SetGuardianAccounts">
      <arg direction="in" type="i" name="guarded"/>
      <arg direction="in" type="i" name="guardian"/>
      <arg direction="in" type="b" name="two_way"/>
      <arg direction="in" type="s" name="passwords_json"/>
    </method>
    <method name="DisableGuardian">
      <arg direction="in" type="s" name="guardian_password"/>
    </method>
  </interface>
</node>
"""

# method name -> polkit action id
# The gating tables and decision live in access.py so they can be tested
# without a D-Bus bus; see tests/test_access.py.
ACTIONS = access.ACTIONS
UID_AWARE = access.UID_AWARE
# keyd's unit on systemd's bus (the name escaped as systemd does: "." is _2e).
NM_NAME = "org.freedesktop.NetworkManager"
NM_PATH = "/org/freedesktop/NetworkManager"
KEYD_UNIT_PATH = "/org/freedesktop/systemd1/unit/keyd_2eservice"

# Methods that run `bootc`, answered from a worker thread instead of the
# main loop. Every bootc command waits for the one sysroot lock, and an
# update holds it for as long as the download takes: a `bootc status`
# asked for meanwhile used to sit on the main loop for all of it, which
# froze the whole daemon — the update's own progress signals included, so
# the admin app said "Starting…" and "Checking…" until it was closed.
# None of these change the policy, which is what makes it safe for them
# to finish off the main loop.
# A YouTube channel search waits on YouTube instead, which is as good a
# reason: the main loop must not stop for the network.
# Tailscale's calls wait on its control server the same way.
IN_BACKGROUND = frozenset({"CheckUpdate", "DeploymentStatus", "SystemHealth", "ListChannels",
                           "SetChannel", "Rollback", "TryImage", "ReturnToKept",
                           "RunAutoUpdate", "RunAutoAppUpdate",
                           "SearchYouTubeChannels",
                           "DiskSecurity", "PrepareDiskRecovery", "ConfirmDiskRecovery",
                           "SetupDiskTpm", "EnrollDiskTpm", "DiskUnlockStatus",
                           "TailscaleStatus", "TailscaleSignIn", "TailscaleSignOut",
                           # Waits for passt to listen (testvm.py).
                           "StartTestVm"})
# SetTailscaleEnabled is not here although it waits on systemctl: it
# changes the policy, which only the main loop may do.

# Seconds to wait on each short bootc command before saying so. A check
# goes to the registry, so it gets longer than reading local status. A pull
# is not here: it runs in its own thread and reports progress instead.
BOOTC_TIMEOUT = {"status": 60, "upgrade": 180, "rollback": 180}

# The image enables Fedora's own update timer as well as kosherd's button.
# While its service runs it holds bootc's lock, and every bootc command of
# ours would wait behind it without a word.
BOOTC_TIMER_SERVICE = "bootc-fetch-apply-updates.service"
UPDATE_BUSY = ("This computer is already downloading an update. The rest of "
               "this page will work again when it finishes.")

SETUP_STAMP = Path("/var/lib/kosher/setup-complete")
GRUB_USER_CFG = Path("/boot/grub2/user.cfg")

# What kosherd keeps in user.cfg besides the boot password. GRUB's static
# preamble sets a visible one-second menu and then sources this file, so
# these lines win: a silent second in which Shift or Esc opens the menu,
# and otherwise straight into the system. Hidden, not zero, on purpose —
# with no countdown there is no moment in which the menu can be reached.
QUIET_MENU_LINES = ("set timeout_style=hidden", "set timeout=1")


def render_grub_user_cfg(existing: str, password_digest: str | None) -> str:
    """The new user.cfg: the password line (kept from `existing` when no new
    digest is given, dropped if `existing` has none), then the quiet-menu
    lines, nothing else of ours duplicated."""
    kept = None
    for line in existing.splitlines():
        if line.startswith("GRUB2_PASSWORD="):
            kept = line
    if password_digest is not None:
        kept = f"GRUB2_PASSWORD={password_digest}"
    lines = [kept] if kept else []
    lines += list(QUIET_MENU_LINES)
    return "\n".join(lines) + "\n"


def write_grub_user_cfg(password_digest: str | None = None,
                        path: Path | None = None) -> bool:
    """Write user.cfg, remounting the boot partition if it is read-only.

    ostree mounts /boot read-only, so a plain write fails with EROFS and
    the first person to set a boot password on a real machine saw exactly
    that. Returns True when something was written, False when the file
    already said what it should — the usual case at every start.
    """
    if path is None:
        path = GRUB_USER_CFG  # looked up now, so a test can point it elsewhere
    try:
        existing = path.read_text()
    except OSError:
        existing = ""
    wanted = render_grub_user_cfg(existing, password_digest)
    if wanted == existing:
        return False
    boot = path.parent.parent
    remounted = False
    try:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(wanted)
        except OSError as e:
            if e.errno != errno.EROFS:
                raise
            res = subprocess.run(["mount", "-o", "remount,rw", str(boot)],
                                 capture_output=True, text=True)
            if res.returncode != 0:
                raise PolicyError(
                    f"could not make {boot} writable: {res.stderr.strip()}") from e
            remounted = True
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(wanted)
        path.chmod(0o600)
    finally:
        if remounted:
            subprocess.run(["mount", "-o", "remount,ro", str(boot)],
                           capture_output=True, text=True)
    return True

ERROR_NAME = "org.kosherlinux.Daemon1.Error"


class FdReply:
    """A method's answer that carries file descriptors (StartTestVm)."""

    def __init__(self, value: GLib.Variant, fds: Gio.UnixFDList):
        self.value, self.fds = value, fds


def _reply(invocation, result) -> None:
    if isinstance(result, FdReply):
        invocation.return_value_with_unix_fd_list(result.value, result.fds)
    else:
        invocation.return_value(result)



def _edit_size(add) -> int:
    """How many entries a family's additions hold, in any list's shape.

    Flat for the word list ({word: replacement}) and the search terms
    ([term, ...]); nested for the content terms ({level: {weight: [...]}}).
    """
    if isinstance(add, list):
        return len(add)
    if not isinstance(add, dict):
        return 0
    total = 0
    for value in add.values():
        if isinstance(value, dict):        # a level, holding weights
            total += sum(len(words) if isinstance(words, list) else 1
                         for words in value.values())
        elif isinstance(value, list):
            total += len(value)
        else:
            total += 1
    return total


def _list_size(doc) -> int:
    """How many entries a list document holds, whatever its shape."""
    if isinstance(doc, list):
        return len(doc)
    if not isinstance(doc, dict):
        return 0
    if isinstance(doc.get("replacements"), dict):
        return len(doc["replacements"])
    terms = doc.get("terms")
    if isinstance(terms, list):
        return len(terms)
    if isinstance(terms, dict):
        return sum(len(words) for by_weight in terms.values()
                   for words in by_weight.values())
    return sum(len(v) if isinstance(v, (list, dict)) else 1
               for v in doc.values())


def _url_pattern(url: str) -> str:
    """An allow rule for one page rather than a whole site."""
    from urllib.parse import urlsplit

    parts = urlsplit(url)
    host = (parts.hostname or "").lower().strip(".").removeprefix("www.")
    path = parts.path or "/"
    return f"{host}{path.rstrip('/') or '/'}"


# How much of a site a grant from the activity log covers.
GRANT_SCOPES = ("page", "folder", "site")


# Where ostree keeps each deployment's tree. A deployment's own
# /usr/share/kosher/VERSION says which POM OS it is, whatever its image
# label says (see _deployment_version).
DEPLOY_ROOT = Path("/ostree/deploy")


def _deployment_version(entry: dict) -> str | None:
    """The POM OS version a deployment carries, read from its own tree.

    bootc's `version` for a deployment is the image's OCI version label,
    and on every build before the label was ours that was Fedora's own
    ("44.20260915.0"), which the admin app duly showed beside the channel
    — "return to previous version ... shows the :edge label and doesn't
    show the actual tag number". The VERSION file has been in every image
    since the first, so it is read from the deployment itself.
    """
    ostree = entry.get("ostree") if isinstance(entry.get("ostree"), dict) else {}
    checksum = ostree.get("checksum")
    if not checksum:
        return None
    stateroot = ostree.get("stateroot") or "default"
    deploy = DEPLOY_ROOT / stateroot / "deploy"
    serial = ostree.get("deploySerial", 0)
    candidates = [deploy / f"{checksum}.{serial}" / "usr/share/kosher/VERSION"]
    try:
        candidates += sorted(deploy.glob(f"{checksum}.*/usr/share/kosher/VERSION"))
    except OSError:
        pass
    for candidate in candidates:
        try:
            text = candidate.read_text().strip()
        except OSError:
            continue
        if text:
            return text
    return None


def _default_categories(mode: str) -> tuple[str, ...]:
    """What an account switched into this mode blocks at the least.

    An admin who moves an account into a filtering mode and walks away
    should still get a filter; "filtered" that filters nothing is the worst
    outcome, because it looks protected and is not. (A NEW account gets the
    complete defaults for its kind of internet — see profiles.MODE_DEFAULTS;
    this is the floor under an existing one that changes mode.)
    """
    from .categories import DEFAULT_BLOCKED

    return DEFAULT_BLOCKED if mode in ("dnsfilter", "filtered", "whitelist") else ()


class Daemon:
    def __init__(self) -> None:
        self.policy = policy_mod.load()
        self.guardian = Guardian()
        self.sessions = SessionStore()
        self._auto_apps_lock = threading.Lock()
        self.app_manager = apps.AppManager(self._on_app_progress, self._on_app_finished)
        self.connection: Gio.DBusConnection | None = None
        # The clock behind the time limits: fed logind's sessions once a
        # minute, it counts, warns, locks and signs out (timekeeper.py).
        self.timekeeper = Timekeeper(
            lambda: self.policy, self._logind_sessions, timelimits.UsageStore(),
            warn=self._emit_time_warning, lock=self._lock_uid,
            terminate=self._terminate_uid)
        # A hotel's or an airport's Wi-Fi that wants a sign-in (wifiportal.py).
        self.wifi_sign_in = wifiportal.SignIn(
            write=self._write_wifi_sign_in, tell=self._emit_wifi_sign_in,
            refused=wifiportal.refused_for_everybody)
        self._wifi_wanted = threading.Event()
        # Whose keyd config is in force: the active session's (keyboard.py).
        self.keyboards = keyboard.Keyboards()
        # A Syncthing install re-renders the ruleset before its service
        # starts, so the new GUI port is closed to other accounts (#213).
        syncthing.firewall_refresh = self._refresh_firewall_from_worker

    def _refresh_firewall_from_worker(self) -> None:
        """apply_policy on the main loop, waited for from a worker thread."""
        if threading.current_thread() is threading.main_thread():
            apply_policy(self.policy)
            return
        done = threading.Event()
        failed: list[Exception] = []

        def work():
            try:
                apply_policy(self.policy)
            except Exception as e:  # noqa: BLE001 - handed back to the worker
                failed.append(e)
            finally:
                done.set()
            return False

        GLib.idle_add(work)
        if not done.wait(180):
            raise syncthing.SyncthingError("the firewall was not refreshed in time")
        if failed:
            raise syncthing.SyncthingError(f"the firewall could not be refreshed: {failed[0]}")

    # ---- lifecycle -------------------------------------------------------

    def run(self) -> int:
        loop = GLib.MainLoop()
        node = Gio.DBusNodeInfo.new_for_xml(INTROSPECTION_XML)
        owner_id = Gio.bus_own_name(
            Gio.BusType.SYSTEM,
            BUS_NAME,
            Gio.BusNameOwnerFlags.NONE,
            lambda conn, name: self._on_bus_acquired(conn, node),
            None,
            lambda conn, name: (log.error("lost bus name %s", name), loop.quit()),
        )
        self._settle_advanced()
        # 1Password's op (#234): at start, then every ten minutes for an
        # install made with `nix profile` rather than the Store.
        self._refresh_onepassword()
        GLib.timeout_add_seconds(600, self._refresh_onepassword)
        try:
            apply_policy(self.policy)
        except Exception:
            log.exception("failed to apply policy at startup; baseline rules remain")
        self._quiet_boot_menu()
        self._convert_app_allowlists()
        self._apply_mct()
        try:
            apps.write_remote_filter()
        except Exception:
            log.exception("could not apply the flatpak remote filter")
        self._warm_app_index()
        # The automatic-update timer follows the policy's schedule, and
        # what waits for a restart is read once now that one has happened.
        try:
            self._apply_auto_timer(self.policy.auto_updates)
        except PolicyError:
            log.exception("could not set the automatic update timer")
        try:
            self._apply_app_update_timer(self.policy.app_update_schedule)
        except PolicyError:
            log.exception("could not set the automatic app update timer")
        threading.Thread(target=self._sync_pending, name="pending-update",
                         daemon=True).start()
        threading.Thread(target=self._watch_wifi_sign_in, name="wifi-sign-in",
                         daemon=True).start()
        # The tailnet forward follows tailscaled, not the policy, so it is
        # checked once tailscaled has had time to come up after a boot.
        # So do the names every account may reach while it is set up
        # (#211), which go into enforcement through a fresh apply.
        from . import tailnet
        tailnet.on_allowed_change = self._tailnet_allowed_changed
        if self.policy.tailscale:
            tailnet.refresh_dns_later()
        else:
            # Switched off: no forward left behind from when it ran.
            threading.Thread(target=tailnet.forget, name="tailscale-dns",
                             daemon=True).start()
        GLib.timeout_add_seconds(APP_INDEX_REFRESH_SECONDS,
                                 lambda: (self._warm_app_index(), True)[1])
        GLib.timeout_add_seconds(TICK_SECONDS, self._time_tick)
        # The spool is capped (usage.MAX_SPOOL_BYTES); folding every few
        # minutes keeps it far below the cap and the counts current.
        GLib.timeout_add_seconds(USAGE_FOLD_SECONDS, self._fold_usage)
        try:
            loop.run()
        finally:
            Gio.bus_unown_name(owner_id)
        return 0

    def _on_bus_acquired(self, connection: Gio.DBusConnection, node: Gio.DBusNodeInfo) -> None:
        self.connection = connection
        connection.signal_subscribe(
            "org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged",
            "/org/freedesktop/DBus", None, Gio.DBusSignalFlags.NONE,
            self._sender_changed, None)
        for iface in node.interfaces:
            connection.register_object(OBJECT_PATH, iface, self._handle_call, None, None)
        log.info("kosherd listening on %s", BUS_NAME)
        # The first look at who is signed in, now that logind is reachable:
        # it also renders the sign-in schedule, so a reboot does not leave
        # /etc/security/time.conf a minute behind the policy.
        self._time_tick()
        # A network joined, left, or found to be holding the computer back.
        connection.signal_subscribe(
            NM_NAME, "org.freedesktop.DBus.Properties", "PropertiesChanged",
            NM_PATH, NM_NAME, Gio.DBusSignalFlags.NONE, self._network_changed, None)
        # Keyboard remaps follow the session on the screen: a switch to
        # another person or to the login screen, and a sign-out, each put
        # the right keyd config in force (keyboard.py).
        for path, iface, member in (
                ("/org/freedesktop/login1/seat/seat0", "org.freedesktop.DBus.Properties",
                 "PropertiesChanged"),
                ("/org/freedesktop/login1", "org.freedesktop.login1.Manager", "SessionNew"),
                ("/org/freedesktop/login1", "org.freedesktop.login1.Manager", "SessionRemoved")):
            connection.signal_subscribe(
                "org.freedesktop.login1", iface, member, path, None,
                Gio.DBusSignalFlags.NONE, lambda *_a: self._refresh_keyboard(), None)
        # keyd starts from the computer's own config alone (its unit's
        # ExecStartPre empties /run/keyd), so a start that lands after a
        # person signed in, or a restart after its panic keys, dropped their
        # files until the next session change asked for them again (#276).
        # systemd says when the unit comes up; the right set goes back then.
        try:
            connection.call_sync(
                "org.freedesktop.systemd1", "/org/freedesktop/systemd1",
                "org.freedesktop.systemd1.Manager", "Subscribe", None, None,
                Gio.DBusCallFlags.NONE, 5000, None)
        except GLib.Error as e:
            log.warning("keyboard: could not ask systemd for keyd's state: %s", e.message)
        connection.signal_subscribe(
            "org.freedesktop.systemd1", "org.freedesktop.DBus.Properties",
            "PropertiesChanged", KEYD_UNIT_PATH, None,
            Gio.DBusSignalFlags.NONE, self._keyd_unit_changed, None)
        self._refresh_keyboard()

    def _keyd_unit_changed(self, _conn, _sender, _path, _iface, _signal, params, _data) -> None:
        """keyd's unit changed state. Up again means its config directory
        holds the computer's file alone: put the person's back. Once now,
        and again a moment later, because the unit is active the instant
        keyd's process starts, a beat before it answers a reload."""
        try:
            changed = params.unpack()[1]
        except (IndexError, TypeError, ValueError):
            return
        if changed.get("ActiveState") != "active":
            return
        self._refresh_keyboard()
        for delay in (1000, 3000):
            GLib.timeout_add(delay, lambda: (self._refresh_keyboard(), False)[1])

    # ---- time limits: the minute tick and logind -------------------------

    def _time_tick(self) -> bool:
        try:
            self.timekeeper.tick()
        except Exception:  # noqa: BLE001 - a bad minute must not stop the clock
            log.exception("time limits: the tick failed")
        return True  # keep the timeout

    def _logind_sessions(self) -> list[Session]:
        """Every logind user session: who, whether it is the active one
        on its seat, and whether the person has gone idle."""
        if self.connection is None:
            return []
        found = []
        listed = self.connection.call_sync(
            "org.freedesktop.login1", "/org/freedesktop/login1",
            "org.freedesktop.login1.Manager", "ListSessions", None,
            GLib.VariantType("(a(susso))"), Gio.DBusCallFlags.NONE, 5000, None,
        ).unpack()[0]
        for session_id, uid, _user, _seat, path in listed:
            props = self.connection.call_sync(
                "org.freedesktop.login1", path,
                "org.freedesktop.DBus.Properties", "GetAll",
                GLib.Variant("(s)", ("org.freedesktop.login1.Session",)),
                GLib.VariantType("(a{sv})"), Gio.DBusCallFlags.NONE, 5000, None,
            ).unpack()[0]
            # Greeter, lock-screen and background sessions are not a person
            # using the computer.
            if props.get("Class", "user") != "user":
                continue
            found.append(Session(id=str(session_id), uid=int(uid),
                                 active=bool(props.get("Active", True)),
                                 idle=bool(props.get("IdleHint", False))))
        return found

    def _active_seat_uid(self) -> int | None:
        """Whose session is on the screen: the uid of seat0's active
        session if it is a person's, None for the login screen or none."""
        if self.connection is None:
            return None
        try:
            session_id, path = self.connection.call_sync(
                "org.freedesktop.login1", "/org/freedesktop/login1/seat/seat0",
                "org.freedesktop.DBus.Properties", "Get",
                GLib.Variant("(ss)", ("org.freedesktop.login1.Seat", "ActiveSession")),
                GLib.VariantType("(v)"), Gio.DBusCallFlags.NONE, 5000, None,
            ).unpack()[0]
            if not session_id:
                return None
            props = self.connection.call_sync(
                "org.freedesktop.login1", path,
                "org.freedesktop.DBus.Properties", "GetAll",
                GLib.Variant("(s)", ("org.freedesktop.login1.Session",)),
                GLib.VariantType("(a{sv})"), Gio.DBusCallFlags.NONE, 5000, None,
            ).unpack()[0]
        except GLib.Error as e:
            log.warning("keyboard: could not ask logind whose session is active: %s", e.message)
            return None
        if props.get("Class") != "user":
            return None
        return int(props["User"][0])

    def _refresh_keyboard(self) -> None:
        try:
            self.keyboards.forget_all_but({s.uid for s in self._logind_sessions()})
            self.keyboards.refresh(self._active_seat_uid())
        except Exception:  # noqa: BLE001 - a keymap must never take the daemon down
            log.exception("keyboard: could not put the right config in force")

    def _lock_uid(self, uid: int) -> None:
        if self.connection is None:
            return
        for session in self._logind_sessions():
            if session.uid != uid:
                continue
            try:
                self.connection.call_sync(
                    "org.freedesktop.login1", "/org/freedesktop/login1",
                    "org.freedesktop.login1.Manager", "LockSession",
                    GLib.Variant("(s)", (session.id,)), None,
                    Gio.DBusCallFlags.NONE, 5000, None)
            except GLib.Error as e:
                log.warning("could not lock session %s of uid %d: %s",
                            session.id, uid, e.message)
        log.info("time limits: locked uid %d", uid)

    def _terminate_uid(self, uid: int) -> None:
        if self.connection is None:
            return
        try:
            self.connection.call_sync(
                "org.freedesktop.login1", "/org/freedesktop/login1",
                "org.freedesktop.login1.Manager", "TerminateUser",
                GLib.Variant("(u)", (uid,)), None,
                Gio.DBusCallFlags.NONE, 10000, None)
        except GLib.Error as e:
            log.error("could not end uid %d's sessions: %s", uid, e.message)
            return
        log.info("time limits: signed out uid %d", uid)

    def _emit_time_warning(self, uid: int, minutes_left: int, reason: str) -> None:
        """Tell the person's session (see timenotify.py) how long is left."""
        if self.connection is None:
            return
        self.connection.emit_signal(
            None, OBJECT_PATH, "org.kosherlinux.Daemon1.Profiles", "TimeWarning",
            GLib.Variant("(iis)", (int(uid), int(minutes_left), str(reason or ""))),
        )

    # ---- dispatch --------------------------------------------------------

    def _sender_changed(self, _conn, _sender, _path, _iface, _signal, params, _data) -> None:
        name, _old, new = params.unpack()
        if name.startswith(":") and not new:
            self.sessions.disconnect(name)

    def _handle_call(self, connection, sender, path, iface, method, params, invocation) -> None:
        with self.sessions.caller(sender):
            self._dispatch(connection, sender, method, params, invocation)

    def _dispatch(self, connection, sender, method, params, invocation) -> None:
        # The policy as it was before this call. A method that changes the
        # in-memory policy and then fails (a save refused by the schema, a
        # service that would not restart) must not leave the change behind:
        # it did once, and every later call failed on the same stale user
        # until the daemon was restarted. On any error the snapshot is put
        # back, so a failed call is a call that did not happen.
        snapshot = None
        try:
            uid = auth.caller_uid(connection, sender)
            needed = approvers(self.policy, uid)
            requirement = access.evaluate(
                method,
                setup_complete=self.setup_complete(),
                session_unlocked=self.sessions.is_unlocked(uid),
                guardian_enabled=bool(needed),
                guardian_proven=self.sessions.has_guardian(
                    uid, needed, fresh=method in access.FRESH_APPROVAL),
            )
            if not requirement.allowed:
                raise PolicyError(requirement.refusal)
            if requirement.polkit_action is not None:
                auth.require(connection, sender, requirement.polkit_action)
            args = list(params.unpack())
            if requirement.needs_guardian:
                # guardian_password is the trailing string argument.
                self._take_approval(uid, needed, "" if method in access.GUARDIAN_FIRST
                                    else args[-1], fresh=method in access.FRESH_APPROVAL)
            # No client-supplied GUI/CLI distinction. Even an unlocked client
            # needs a new system authorization for each protected operation.
            if requirement.confirm_change:
                auth.require(connection, sender, auth.CONFIRM_PROTECTED, method)
            if needed and method in access.GUARDIAN_GATED - access.FRESH_APPROVAL:
                self.sessions.extend_guardian(uid, needed)
            if method in IN_BACKGROUND:
                threading.Thread(target=self._answer_in_background, daemon=True,
                                 name=f"call-{method}",
                                 args=(method, args, uid, sender, invocation),
                                 kwargs={"approved": bool(needed)}).start()
                return
            snapshot = copy.deepcopy(self.policy)
            result = getattr(self, f"impl_{method}")(*args, _uid=uid) \
                if method in UID_AWARE else getattr(self, f"impl_{method}")(*args)
            _reply(invocation, result)
            log.info("%s by %s (uid %s): ok", method, sender, uid)
            if method in access.CHANGES:
                self._note_change(method, args, by=uid, approved=bool(needed))
        except (auth.NotAuthorized, GuardianError, PolicyError, AppError, KeyError, ValueError,
                TestVmError) as e:
            self._roll_back(snapshot, method)
            log.warning("%s by %s refused: %s", method, sender, e)
            invocation.return_dbus_error(ERROR_NAME, str(e))
        except GLib.Error as e:
            # A system service we called (accountsservice, polkit, ...) said no —
            # pass its message through instead of masking it as 'internal error'.
            self._roll_back(snapshot, method)
            log.warning("%s by %s failed downstream: %s", method, sender, e.message)
            invocation.return_dbus_error(ERROR_NAME, e.message)
        except Exception as e:  # noqa: BLE001 - daemon must not crash on a bad call
            self._roll_back(snapshot, method)
            log.exception("%s failed", method)
            invocation.return_dbus_error(ERROR_NAME, f"internal error: {e}")

    def _answer_in_background(self, method, args, uid, sender, invocation,
                              approved: bool = False) -> None:
        """Run one IN_BACKGROUND method on this thread and hand the answer
        back to the main loop, where D-Bus replies and the activity log
        are written. Errors are sorted the way _handle_call sorts them."""
        result = message = None
        try:
            impl = getattr(self, f"impl_{method}")
            result = impl(*args, _uid=uid) if method in UID_AWARE else impl(*args)
        except (PolicyError, KeyError, ValueError, TestVmError) as e:
            log.warning("%s by %s refused: %s", method, sender, e)
            message = str(e)
        except GLib.Error as e:
            log.warning("%s by %s failed downstream: %s", method, sender, e.message)
            message = e.message
        except Exception as e:  # noqa: BLE001 - daemon must not crash on a bad call
            log.exception("%s failed", method)
            message = f"internal error: {e}"

        def reply():
            if message is not None:
                invocation.return_dbus_error(ERROR_NAME, message)
                return False
            _reply(invocation, result)
            log.info("%s by %s (uid %s): ok", method, sender, uid)
            if method in access.CHANGES:
                self._note_change(method, args, by=uid, approved=approved)
            return False

        GLib.idle_add(reply)

    def _roll_back(self, snapshot, method: str) -> None:
        """Put the in-memory policy back to what it was before a failed call."""
        if snapshot is None or snapshot == self.policy:
            return
        self.policy = snapshot
        log.warning("%s failed part-way; the policy was put back", method)

    def _take_approval(self, uid: int, needed, password: str, *, fresh: bool = False) -> None:
        """Accept a password sent along with a protected change, or say
        whose approval the change is waiting for."""
        waiting = self.sessions.outstanding(uid, needed, fresh=fresh)
        if not password or len(waiting) != 1:
            raise GuardianError(self._approval_wanted(waiting))
        self._approve(uid, waiting[0], password)

    def _approval_wanted(self, waiting: list[int]) -> str:
        if waiting == [SHARED]:
            return "this needs the guardian password"
        names = " and ".join(self._name_of(a) for a in waiting)
        return f"this needs the approval of {names}"

    def _approve(self, uid: int, approver: int, password: str) -> None:
        """Check one approver's password and remember it for `uid`."""
        if approver == SHARED:
            if not self.guardian.verify(password):
                raise GuardianError("guardian password incorrect")
        elif not self._account_password(approver).verify(password):
            raise GuardianError(f"that is not {self._name_of(approver)}'s password")
        self.sessions.grant_guardian(uid, approver)

    def _account_password(self, uid: int) -> AccountPassword:
        user = self.policy.user(uid)
        if user is None or not user.admin:
            raise GuardianError(f"{self._name_of(uid)} is not an administrator of "
                                "this computer")
        return AccountPassword(user.username, uid)

    def _note_change(self, method: str, args: list, *, by: int,
                     approved: bool = False) -> None:
        """One line in the activity log saying who changed what.

        In a household with two admins and a guardian, "who set this?" is a
        real question. Passwords never go in: the trailing guardian argument
        of a gated method is dropped, and the guardian methods log no
        arguments at all. `approved` is whether the caller has a guardian,
        so a protected change by them went ahead with that approval.
        """
        from . import activity

        try:
            kept = list(args)
            if method in access.GUARDIAN_GATED - access.GUARDIAN_FIRST and kept:
                kept = kept[:-1]
            if method in access.NO_ARGS_LOGGED:
                kept = []
            target = kept[0] if kept and isinstance(kept[0], int) \
                and not isinstance(kept[0], bool) and method in access.PER_USER else -1
            activity.record("kosherd", activity.CHANGE, target, by=by,
                            method=method, args=kept,
                            guardian=approved and method in access.GUARDIAN_GATED)
        except Exception:  # noqa: BLE001 - the log is a convenience
            log.debug("could not record a change", exc_info=True)

    def _save_and_apply(self) -> None:
        policy_mod.save(self.policy)
        apply_policy(self.policy)
        self._apply_mct()
        self._apply_time()
        if self.connection:
            self.connection.emit_signal(
                None, OBJECT_PATH, "org.kosherlinux.Daemon1.Profiles", "PolicyChanged",
                GLib.Variant("(i)", (self.policy.revision,)),
            )

    def _apply_time(self) -> None:
        """Re-render the sign-in schedule and re-judge everyone signed in,
        so a limit changed in the admin app is live at once."""
        try:
            self.timekeeper.policy_changed()
        except Exception:  # noqa: BLE001 - never let the clock block the firewall path
            log.exception("time limits could not be re-applied")

    def _apply_mct(self) -> None:
        try:
            from . import desktoplimits

            desktoplimits.apply(self.policy)
        except Exception:  # noqa: BLE001 - desktop limits must not block network enforcement
            log.exception("desktop limits could not be applied")
        try:
            from .mct import apply_malcontent

            apply_malcontent(self.policy)
        except Exception:  # noqa: BLE001 - app filters must not block the firewall path
            log.exception("malcontent application failed; network policy is still applied")

    _index_thread: threading.Thread | None = None
    _index_retry_pending = False

    def _warm_app_index(self) -> bool:
        """Load the store's app list on a worker thread, then re-judge
        which installed apps each account may run — malcontent applied
        before the index was in memory could only go by the approved list.
        While the list cannot be had (offline, or the network not up yet
        at boot) it tries again soon. Returns whether a load was started."""
        if self._index_thread is not None and self._index_thread.is_alive():
            return False

        def work():
            known, fresh = apps.warm_index()
            if known:
                log.info("app index ready: %d apps%s", known,
                         "" if fresh else " (a stale copy; the refresh failed)")
                GLib.idle_add(lambda: (self._apply_mct(), False)[1])
            if not fresh:
                GLib.idle_add(self._retry_app_index_soon)

        self._index_thread = threading.Thread(target=work, daemon=True, name="app-index")
        self._index_thread.start()
        return True

    def _retry_app_index_soon(self) -> bool:
        if not self._index_retry_pending:
            self._index_retry_pending = True
            log.info("the app list could not be refreshed; trying again in %d s",
                     APP_INDEX_RETRY_SECONDS)
            GLib.timeout_add_seconds(APP_INDEX_RETRY_SECONDS, self._retry_app_index)
        return False

    def _retry_app_index(self) -> bool:
        self._index_retry_pending = False
        self._warm_app_index()
        return False

    def _convert_app_allowlists(self) -> None:
        """Turn the older per-account allow-list of runnable apps into the
        blocked-apps list it means today: every installed app that was
        not on it. Once, at start-up, when what is installed can be seen;
        an account whose list cannot be converted yet keeps it, and
        malcontent still honours it."""
        users = [u for u in self.policy.users if u.apps]
        if not users:
            return
        try:
            installed = apps.installed_refs()
        except Exception as e:  # noqa: BLE001 - convert when flatpak can be asked
            log.warning("app allow-lists not converted yet: %s", e)
            return
        for user in users:
            user.blocked_apps = sorted(set(user.blocked_apps)
                                       | (installed - set(user.apps)))
            user.apps = []
            log.info("uid %d: app allow-list converted to %d blocked apps",
                     user.uid, len(user.blocked_apps))
        try:
            policy_mod.save(self.policy)
        except Exception:  # noqa: BLE001
            log.exception("could not save the converted app lists")

    def _account_for(self, uid: int) -> UserPolicy:
        """Whose app rules apply to a caller: the managed account or the
        guest by uid; an administrator's view for root; and for an
        account kosherd does not manage, the strict default."""
        found = next((u for u in self.policy.effective_users() if u.uid == uid), None)
        if found is not None:
            return found
        return UserPolicy(uid=uid, username=str(uid), mode="filtered", admin=(uid == 0))

    @staticmethod
    def _app_entry(ref: str, approved: list[dict]) -> dict:
        """What is known about an app: its index entry, else its approved
        entry, else a bare ref (which appaccess fails closed on)."""
        index = apps.cached_index_by_ref() or {}
        if ref in index:
            return index[ref]
        return next((a for a in approved if a.get("ref") == ref), {"ref": ref})

    # ---- Profiles --------------------------------------------------------

    def impl_GetPolicy(self):
        return GLib.Variant("(s)", (json.dumps(self.policy.to_dict()),))

    def impl_SetFilterMode(self, uid: int, mode: str, _guardian_pw: str):
        if mode not in MODES:
            raise PolicyError(f"unknown mode {mode!r}")
        user = self.policy.account(uid)
        if user is None:
            raise PolicyError(f"uid {uid} is not managed")
        user.mode = mode
        # Entering a filtering mode with nothing to filter is the trap the
        # defaults exist to prevent; an account switched from "unfiltered"
        # has an empty list and would otherwise stay wide open.
        if not user.blocked_categories:
            user.blocked_categories = list(_default_categories(mode))
        self._save_and_apply()
        return None

    def impl_ListWhitelistBundles(self):
        """The ready-made approved-site lists a whitelist account can switch on."""
        from . import whitelists

        return GLib.Variant("(s)", (json.dumps(whitelists.describe()),))

    def impl_SetWhitelistBundles(self, uid: int, bundles: list[str], _guardian_pw: str):
        from . import whitelists

        user = self.policy.account(uid)
        if user is None:
            raise PolicyError(f"uid {uid} is not managed")
        known = whitelists.keys()
        unknown = sorted({str(b) for b in bundles} - known)
        if unknown:
            raise PolicyError(f"unknown approved-site list(s): {', '.join(unknown)}")
        user.whitelist_bundles = sorted({str(b) for b in bundles})
        self._save_and_apply()
        return None

    def impl_SetWhitelist(self, uid: int, domains: list[str], _guardian_pw: str):
        user = self.policy.account(uid)
        if user is None:
            raise PolicyError(f"uid {uid} is not managed")
        user.whitelist = sorted(set(domains))
        self._save_and_apply()
        return None

    # Which lists a family may edit, and how many entries an edit may hold.
    # "They can add or remove, but a handful tops" is the design: a cap
    # this low is not a limitation, it is the statement that a family who
    # needs to add fifty words has been given a list that is not finished.
    EDITABLE_LISTS = ("wordlist.json", "search-blocklist.json",
                      "content-terms.json")
    MAX_EDITS = 100

    def impl_GetListEdits(self, list_name: str):
        from . import lists

        if list_name not in self.EDITABLE_LISTS:
            raise PolicyError(f"{list_name} cannot be edited here")
        shipped, override = lists.read(list_name)
        edits = override if lists.is_delta(override) else {}
        return GLib.Variant("(s)", (json.dumps({
            "add": edits.get("add") or {},
            "remove": edits.get("remove") or [],
            "shipped": _list_size(shipped),
        }),))

    def impl_EditList(self, list_name: str, add_json: str, remove: list,
                      _guardian_pw: str):
        """Record a family's additions and removals for one list.

        Stored as a delta on top of whatever ships, so a family that adds
        one word keeps receiving every later improvement to the list. A
        copy of the whole list would freeze them at today's version and
        nobody would notice for a year.
        """
        from . import lists

        if list_name not in self.EDITABLE_LISTS:
            raise PolicyError(f"{list_name} cannot be edited here")
        try:
            add = json.loads(add_json or "{}")
        except ValueError as e:
            raise PolicyError(f"not valid JSON: {e}") from None
        if not isinstance(add, (dict, list)):
            raise PolicyError("additions must be an object or a list")
        if _edit_size(add) > self.MAX_EDITS or len(remove) > self.MAX_EDITS:
            raise PolicyError(
                f"at most {self.MAX_EDITS} entries may be added or removed; "
                "a list that needs more than that is not finished, and "
                "should be fixed for everybody rather than here")
        lists.save_delta(list_name, add=add, remove=list(remove))
        # The proxy and the search service load the lists when they start;
        # apply restarts them because the lists changed (apply.py,
        # _restart_if_changed), and renders the resolver's category blocks.
        self._save_and_apply()
        log.info("edited %s: +%s -%s", list_name, len(add), len(remove))
        return None

    def impl_FilterStatus(self):
        """What is actually being enforced right now, as opposed to configured.

        A filter that has quietly stopped doing something is worse than one
        that never did it, because the family is relying on it. Everything
        here is a fact about this machine at this moment, not a setting.
        """
        from . import vision

        status = {"pictures": vision.NO_MODEL, "detect_ms": None,
                  "services": {}}
        try:
            status.update(json.loads(vision.STATUS_PATH.read_text()))
        except (OSError, ValueError):
            # Nothing has been judged yet, or nobody is in a mode that
            # judges. Neither is a fault; say so rather than guess.
            status["pictures"] = "unknown"

        from . import mitmca, selfcheck

        from . import lists as lists_mod

        found = selfcheck.datasets()
        status["lists"] = found
        status["lists_version"] = lists_mod.portal_version()
        from . import catalogsync

        status["catalog_version"] = catalogsync.installed_version()
        status["problems"] = selfcheck.problems(found) + \
            selfcheck.empty_accounts(self.policy.effective_users())

        for service in ("kosher-mitm.service", "kosher-dns.service",
                        "kosher-search.service", "kosher-searxng.service"):
            result = subprocess.run(["systemctl", "is-active", service],
                                    capture_output=True, text=True)
            status["services"][service] = result.stdout.strip() or "unknown"

        needed = {
            "kosher-mitm.service": any(u.mode in PROXIED_MODES
                                       for u in self.policy.effective_users()),
            "kosher-dns.service": True,
            "kosher-search.service": any(
                u.mode not in ("unfiltered", "none")
                for u in self.policy.effective_users()),
        }
        # Only when somebody is actually inspected: a certificate nobody
        # needs is not a fault, and a warning that does not matter teaches
        # people to ignore warnings.
        if any(u.mode in INSPECTED_MODES for u in self.policy.effective_users()):
            ok, why = mitmca.installed()
            status["inspection_ca"] = "ok" if ok else "broken"
            if why:
                status["problems"].append(why)
        else:
            status["inspection_ca"] = "not needed"

        status["degraded"] = [
            name for name, must_run in needed.items()
            if must_run and status["services"].get(name) != "active"
        ]
        return GLib.Variant("(s)", (json.dumps(status),))

    def impl_ListRequests(self):
        from . import accessreq

        found = []
        for document in accessreq.pending():
            user = self.policy.user(document["uid"])
            found.append({**document,
                          "username": user.username if user else "?",
                          "mode": user.mode if user else "?"})
        return GLib.Variant("(s)", (json.dumps(found),))

    def impl_ApproveRequest(self, request_id: str, whole_site: bool,
                            _guardian_pw: str):
        """Grant a request, in the terms of the account's own mode.

        A whitelist account needs the domain on its whitelist; a filtered
        account needs an allow rule ahead of whatever blocked it. Making
        the admin work out which is exactly the friction that gets a filter
        switched off.
        """
        from urllib.parse import urlsplit

        from . import accessreq

        document = accessreq.resolve(request_id)
        if document is None:
            raise PolicyError("that request is no longer waiting")
        user = self.policy.user(document["uid"])
        if user is None:
            raise PolicyError("that account is no longer managed")
        host = self._grant(user, document["url"], whole_site)
        log.info("approved access for uid %d to %s", user.uid, host)
        return None

    def impl_AllowUrl(self, uid: int, url: str, whole_site: bool,
                      _guardian_pw: str):
        """Allow a page the filter blocked, straight from the activity
        view — the same grant as approving a request, without waiting for
        the person to ask."""
        user = self.policy.account(uid)
        if user is None:
            raise PolicyError(f"uid {uid} is not managed")
        host = self._grant(user, url, whole_site)
        log.info("allowed uid %d to %s from the activity log", uid, host)
        return None

    def impl_BypassUrl(self, uid: int, url: str, whole_site: bool,
                       _guardian_pw: str):
        """Let a page, or a whole site, through with nothing on it filtered
        (#273): the level above allowing, for a site the administrator
        trusts outright. Only a filtered account reads pages, so only there
        is there anything to bypass."""
        user = self.policy.account(uid)
        if user is None:
            raise PolicyError(f"uid {uid} is not managed")
        if user.mode != "filtered":
            raise PolicyError("only a filtered account's pages are read; "
                              "there is nothing to bypass in this mode")
        host = self._grant(user, url, whole_site, action="bypass")
        log.info("uid %d now reaches %s with nothing filtered", uid, host)
        return None

    def impl_GrantUrl(self, uid: int, url: str, level: str, scope: str,
                      _guardian_pw: str):
        """From the activity log: one page, its folder or the whole site,
        allowed, with its pictures shown, or bypassed. Pictures and bypass
        are levels of what the proxy reads, so only a filtered account has
        them; allowing works in any mode, as AllowUrl does."""
        if level not in ("allow", "pictures", "bypass"):
            raise PolicyError(f"unknown level {level!r}")
        if scope not in GRANT_SCOPES:
            raise PolicyError(f"unknown scope {scope!r}")
        user = self.policy.account(uid)
        if user is None:
            raise PolicyError(f"uid {uid} is not managed")
        if level != "allow" and user.mode != "filtered":
            raise PolicyError("only a filtered account's pages are read; "
                              "allowing is all there is in this mode")
        host = self._grant(user, url, scope, action=level)
        log.info("uid %d: %s %s (%s) from the activity log", uid, level, host, scope)
        return None

    def _grant(self, user, url: str, scope, action: str = "allow") -> str:
        """Open one page, its folder or one site for an account, in the
        terms of its mode: a whitelist entry, or a rule ahead of the rest.
        A rule the account already has for the same pattern is replaced, so
        allowing and then bypassing a site leaves one rule, not two. scope
        is "page", "folder" or "site"; True and False are the whole site
        and the page, as AllowUrl and BypassUrl pass it."""
        from urllib.parse import urlsplit

        if isinstance(scope, bool):
            scope = "site" if scope else "page"

        parts = urlsplit(url)
        host = (parts.hostname or "").lower().strip(".")
        if not host:
            raise PolicyError("that request has no address")

        if user.mode == "whitelist":
            if host not in user.whitelist:
                user.whitelist = sorted({*user.whitelist, host})
        else:
            pattern = {"site": host, "page": _url_pattern(url),
                       "folder": urlrules.folder_of(url) or host}[scope]
            if not any(r.get("pattern") == pattern and r.get("action") == action
                       for r in user.rules):
                # Ahead of the existing rules: a rule added after the one
                # that blocked the page would never be reached.
                user.rules = [{"action": action, "pattern": pattern},
                              *[r for r in user.rules if r.get("pattern") != pattern]]
        self._save_and_apply()
        return host

    def impl_ListActivity(self, since: int, uid: int):
        """What the filter did, newest first. uid -1 means everyone.

        Usernames ride along so the app never has to join; an account that
        has since been removed shows as "?" rather than vanishing, because
        what was blocked for it still happened.
        """
        from . import activity

        self._trim_activity()
        names = {u.uid: u.username for u in self.policy.users}
        guest_uid = getattr(self.policy.guest, "uid", None)
        if guest_uid is not None:
            names.setdefault(guest_uid, "Guest")
        found = []
        for document in activity.events(since, None if uid < 0 else uid):
            entry = dict(document)
            entry["username"] = names.get(document["uid"], "?")
            if document["kind"] == activity.CHANGE:
                entry["by_username"] = names.get(document.get("by"), "?")
            found.append(entry)
        return GLib.Variant("(s)", (json.dumps(found),))

    def impl_ActivitySummary(self):
        """Today's counts per account, for the cards on the family board."""
        from . import activity

        found = activity.events(activity.day_start())
        counts = {str(uid): entry
                  for uid, entry in activity.summary(found).items()}
        return GLib.Variant("(s)", (json.dumps(counts),))

    def impl_Usage(self):
        """Traffic, blocks and filter time per account, for today, the
        past week, the past month and all time (usage.py). Folds what the
        proxy and the search service have written first, so the page is
        never more than a minute behind."""
        from . import usage

        self._fold_usage()
        return GLib.Variant("(s)", (json.dumps(usage.report(usage.load())),))

    def _fold_usage(self) -> bool:
        from . import usage

        try:
            usage.fold()
        except Exception:  # noqa: BLE001 - a bad fold must not stop the timer
            log.exception("usage: could not fold the spool")
        return True  # keep the timeout

    _activity_trimmed_at = 0.0

    def _trim_activity(self) -> None:
        import time

        from . import activity

        now = time.monotonic()
        if now - self._activity_trimmed_at < 3600:
            return
        self._activity_trimmed_at = now
        activity.trim()

    def impl_DismissRequest(self, request_id: str):
        from . import accessreq

        accessreq.resolve(request_id)
        return None

    def _managed(self, uid: int):
        user = self.policy.account(uid)
        if user is None:
            raise PolicyError(f"uid {uid} is not managed")
        return user

    def impl_SetMediaLevel(self, uid: int, level: str, _guardian_pw: str):
        from .policy import MEDIA_LEVELS

        if level not in MEDIA_LEVELS:
            raise PolicyError(f"unknown media level {level!r}")
        self._managed(uid).media_level = level
        self._save_and_apply()
        return None

    def impl_SetFilterAI(self, uid: int, enabled: bool, _guardian_pw: str):
        self._managed(uid).filter_ai = enabled
        self._save_and_apply()
        return None

    def impl_SetLanguageFilter(self, uid: int, setting: str, _guardian_pw: str):
        from .language import MODES as LANGUAGE_MODES

        if setting not in LANGUAGE_MODES:
            raise PolicyError(f"unknown language setting {setting!r}")
        self._managed(uid).language_filter = setting
        self._save_and_apply()
        return None

    def impl_SetYouTube(self, uid: int, settings_json: str, _guardian_pw: str):
        from .policy import YOUTUBE_CATEGORIES

        try:
            settings = json.loads(settings_json or "{}")
        except ValueError as e:
            raise PolicyError(f"not valid JSON: {e}") from None
        if not isinstance(settings, dict):
            raise PolicyError("YouTube settings must be an object")
        restrict = settings.get("restrict", "moderate")
        if restrict not in ("none", "moderate", "strict"):
            raise PolicyError(f"unknown restricted mode {restrict!r}")
        unknown = set(settings.get("blocked_categories", [])) - set(YOUTUBE_CATEGORIES)
        if unknown:
            raise PolicyError(f"unknown YouTube categories: {sorted(unknown)}")
        self._managed(uid).youtube = settings
        self._save_and_apply()
        return None

    def impl_SetCalm(self, uid: int, settings_json: str, _guardian_pw: str):
        """The calmer addictive sites (#179): which of them an account
        gets calmed, the feed-item cap, and each site's daily budget."""
        from . import calm as calm_mod

        try:
            settings = json.loads(settings_json or "{}")
        except ValueError as e:
            raise PolicyError(f"not valid JSON: {e}") from None
        try:
            settings = calm_mod.normalize(settings)
        except ValueError as e:
            raise PolicyError(str(e)) from None
        self._managed(uid).calm = settings
        self._save_and_apply()
        return None

    def impl_SearchYouTubeChannels(self, query: str):
        """Channels matching a name, so an admin approves one by picking it
        instead of copying its ID out of an address (see ytsearch)."""
        try:
            found = ytsearch.search_channels(query)
        except ytsearch.SearchError as e:
            raise PolicyError(str(e)) from None
        return GLib.Variant("(s)", (json.dumps(found),))

    def impl_SetLayout(self, uid: int, layout: str):
        """Choose how an account's desktop is laid out.

        Not guardian-gated and saved without re-rendering enforcement: the
        filter is per-uid at the network layer and does not care which
        shell draws the windows. What does change is which session the
        login screen offers first — the advanced layout is a separate
        session — so the account's default session is updated alongside.
        """
        from .policy import LAYOUTS

        if layout not in LAYOUTS:
            raise PolicyError(f"unknown layout {layout!r}")
        user = self._managed(uid)
        previous = user.layout
        user.layout = layout
        try:
            self._save_only()
        except Exception:
            user.layout = previous
            raise
        self._accounts_set_session(uid, layout)
        log.info("uid %d desktop layout -> %s", uid, layout)
        return None

    def impl_SetCoverStyle(self, uid: int, style: str):
        """How a kept-but-partly-hidden picture is covered for this account.

        Cosmetic — what is judged and when is the media level — so no
        guardian gate; but the proxy reads it from the rendered rules, so
        it is saved AND applied.
        """
        from .policy import COVER_STYLES

        if style not in COVER_STYLES:
            raise PolicyError(f"unknown cover style {style!r}")
        self._managed(uid).cover_style = style
        self._save_and_apply()
        return None

    def impl_SetAdBlock(self, enabled: bool, _guardian_pw: str):
        """Ads and trackers blocked at the resolvers for every account.

        Machine-wide, like a Pi-hole: all DNS on this machine is forced
        through its own resolvers, so this reaches every browser and app.
        Switching it OFF is what the guardian gate protects — an ad network
        is also where immodest imagery arrives uninvited.
        """
        self.policy.adblock = bool(enabled)
        self._save_and_apply()
        return None

    def impl_SetAdBlockAllowed(self, hosts: list[str], _guardian_pw: str):
        """Hosts the ad blocker leaves reachable although the tracker lists
        carry them (#265), replacing the previous additions. The built-in
        payment-security set is not part of this and cannot be shortened
        here. The proxy's category step steps aside for them too.

        Guardian-gated: each entry is a host every account can then reach.
        Every entry is checked before anything changes, so a bad one
        leaves the list as it was.
        """
        from . import paymentsecurity

        try:
            extra = [paymentsecurity.normalize(h) for h in hosts]
        except ValueError as e:
            raise PolicyError(str(e)) from None
        self.policy.adblock_allowed = sorted(
            {h for h in extra if not paymentsecurity.is_builtin(h)})
        self._save_and_apply()
        return None

    def impl_SetTimeLimits(self, uid: int, settings_json: str, _guardian_pw: str):
        """How long, and when, an account may be signed in.

        Guardian-gated in both directions, like every other filter setting:
        a shorter limit costs nothing to prove and a longer one is exactly
        the change dual control exists for. Administrators cannot be limited
        at all — a parent must always be able to sign in and change things.
        """
        try:
            settings = timelimits.parse(json.loads(settings_json or "{}"))
        except ValueError as e:   # TimeError is a ValueError; so is bad JSON
            raise PolicyError(f"time settings not accepted: {e}") from None
        user = self._managed(uid)
        if getattr(user, "admin", False):
            raise PolicyError("administrators are never limited; make this "
                              "account a user account first")
        user.time = settings
        self._save_and_apply()
        return None

    def impl_SetDeveloperTools(self, uid: int, enabled: bool, _guardian_pw: str):
        """May this account use the Nix daemon and reach the package
        registries itself (#123)?

        Guardian-gated like a filter change: on, the account can build
        anything in nixpkgs and its builds fetch through the builders'
        proxy identity rather than the account's own. Off is the default
        and the Store still installs catalogue apps for it, as root into
        its profile. Turning it on hands the account its own profile
        directory, which kosherd may have been writing as root until now.
        """
        import pwd
        import shutil

        user = self._managed(uid)
        user.developer_tools = bool(enabled)
        # Signing in over SSH and test machines are part of developer
        # tools: they go with them, and do not come back on their own when
        # they are turned on again.
        if not enabled:
            user.ssh_in = False
            user.test_vms = False
        if enabled:
            try:
                home = Path(pwd.getpwuid(uid).pw_dir)
                state = home / ".local/state/nix"
                if state.exists():
                    for path in [state, *state.rglob("*")]:
                        shutil.chown(path, uid, pwd.getpwuid(uid).pw_gid)
            except (KeyError, OSError) as e:
                log.warning("could not hand uid %d its nix profile: %s", uid, e)
        self._save_and_apply()
        return None

    def impl_SetSshIn(self, uid: int, enabled: bool, _guardian_pw: str):
        """May this account be signed in to from another machine over SSH,
        with a key in its own ~/.ssh/authorized_keys (sshin.py)?

        Guardian-gated: whatever arrives over the connection is not read
        by the filter. Only for an account with developer tools on; apply
        writes sshd's list and starts or stops it.
        """
        user = self._managed(uid)
        if enabled and not user.developer_tools:
            raise PolicyError("turn developer tools on for this account first")
        user.ssh_in = bool(enabled)
        self._save_and_apply()
        return None

    def impl_SetTestVms(self, uid: int, enabled: bool, _guardian_pw: str):
        """May this account run POM OS test machines with a network of
        their own (#307, testvm.py)?

        Guardian-gated: what the machine sends is not read by this
        computer's proxy, and its developer is root in it. Only for an
        account with developer tools on. Off ends the account's running
        sessions: apply does it, after the ruleset is loaded.
        """
        user = self._managed(uid)
        if enabled and not user.developer_tools:
            raise PolicyError("turn developer tools on for this account first")
        user.test_vms = bool(enabled)
        self._save_and_apply()
        return None

    def impl_StartTestVm(self, uid: int, ssh_port: int, host_ports: list[int], _uid: int):
        """A test machine's network for the caller (#307): passt, as
        kosher-testvm, on one end of a socket pair; the caller gets the
        other end, which QEMU takes as `-netdev stream,addr.type=fd`.

        `uid` is -1 or the caller's own; only root may name another
        account, which is how the VM suites, which have no seat, test it.
        """
        from . import testvm

        target = _uid if uid < 0 else uid
        if target != _uid and _uid != 0:
            raise PolicyError("a test machine's network is for your own account")
        session, ours = testvm.start(self.policy, target, int(ssh_port),
                                     [int(p) for p in host_ports])
        fds = Gio.UnixFDList.new()
        index = fds.append(ours.fileno())
        ours.close()  # the list holds its own duplicate
        return FdReply(GLib.Variant("(hs)", (index, json.dumps(session.public()))), fds)

    def impl_StopTestVm(self, session_id: str, _uid: int):
        from . import testvm

        testvm.stop(_uid, session_id)
        return None

    def impl_TestVmStatus(self, _uid: int):
        """May the caller run test machines with their own network, and
        which of theirs are running."""
        from . import testvm

        allowed = _uid in {u.uid for u in self.policy.test_vm_accounts()}
        status = {"allowed": allowed,
                  "available": testvm.service_uid() is not None,
                  "sessions": testvm.sessions_of(_uid)}
        return GLib.Variant("(s)", (json.dumps(status),))

    def impl_SetBuildSources(self, hosts: list[str], _guardian_pw: str):
        """The hosts an administrator adds to where a Nix build may
        download from (#199), replacing the previous additions. The
        built-in list is not part of this and cannot be shortened here.

        Guardian-gated: another host is more of the web a build reaches.
        Every entry is checked before anything changes, so a bad one
        leaves the list as it was.
        """
        from . import buildsources

        try:
            extra = [buildsources.normalize(h) for h in hosts]
        except ValueError as e:
            raise PolicyError(str(e)) from None
        builtin = set(buildsources.DEFAULT_BUILD_SOURCES)
        self.policy.build_sources_extra = sorted(
            {h for h in extra if h not in builtin})
        self._save_and_apply()
        return None

    def impl_SetBootMenuPassword(self, password: str, _guardian_pw: str):
        """Password-protect the boot menu on a machine installed before the
        wizard did it by default (#129), or change the password. Guardian-
        gated: the menu is the way round every other protection."""
        if len(password or "") < 6:
            raise PolicyError("the boot menu password needs at least 6 characters")
        self._set_grub_password(password)
        return None

    def impl_BootMenuProtected(self):
        """Is a boot-menu password set on this machine? Read from user.cfg,
        which GRUB reads at every start."""
        try:
            text = GRUB_USER_CFG.read_text()
        except OSError:
            text = ""
        return GLib.Variant("(b)", ("GRUB2_PASSWORD=grub.pbkdf2." in text,))

    def impl_SetNetworkAccess(self, uid: int, video_calls: bool, extra_ports_json: str,
                              _guardian_pw: str):
        """What this account may reach beyond the web (see nft.py).

        Guardian-gated in both directions like every filter setting: turning
        video calls on opens the one channel the filter cannot read, and an
        extra port is a door the proxy never sees behind. The special ports
        are refused by name — 53 belongs to the resolver, 80 and 443 to the
        proxy — because granting them would silently undo the filter.
        """
        try:
            ports = json.loads(extra_ports_json or "[]")
        except ValueError:
            raise PolicyError("extra ports must be a JSON list of numbers") from None
        if not isinstance(ports, list) or not all(isinstance(p, int) and not isinstance(p, bool)
                                                 for p in ports):
            raise PolicyError("extra ports must be a JSON list of numbers")
        if len(ports) > 20:
            raise PolicyError("at most 20 extra ports")
        for port in ports:
            if not 1 <= port <= 65535:
                raise PolicyError(f"{port} is not a port")
            if port in (53, 80, 443):
                raise PolicyError(f"port {port} is the filter's own and cannot be opened directly")
            if port in syncthing.OUT_TCP:
                raise PolicyError(f"port {port} is only for Syncthing; allow Syncthing "
                                  "for this account instead")
        user = self._managed(uid)
        user.video_calls = bool(video_calls)
        user.extra_ports = sorted(set(ports))
        self._save_and_apply()

    def impl_SetLanHosts(self, uid: int, hosts: list[str], _guardian_pw: str):
        """Explicit permission for named home-network web devices (F6)."""
        from .webguard import normalize_lan_hosts

        user = self._managed(uid)
        try:
            normalized = normalize_lan_hosts(hosts)
        except ValueError as error:
            raise PolicyError(str(error)) from None
        user.lan_hosts = normalized
        self._save_and_apply()
        return None

    def impl_SetSsh(self, uid: int, anywhere: bool, hosts_json: str, _guardian_pw: str):
        """SSH to other machines (#257): the listed ones, or anywhere. An
        entry may name its port (`git.example.org:222`); 22 otherwise.

        Guardian-gated like every widening of what an account reaches. An
        SSH connection cannot be read, and a tunnel through one reaches
        anything, so the list is the control: a name, an address, a range
        or `tailnet`. Anywhere is the administrator's call, in words.
        """
        try:
            hosts = json.loads(hosts_json or "[]")
        except ValueError:
            raise PolicyError("SSH machines must be a JSON list of strings") from None
        if not isinstance(hosts, list) or not all(isinstance(h, str) for h in hosts):
            raise PolicyError("SSH machines must be a JSON list of strings")
        hosts = list(dict.fromkeys(h.strip().lower() for h in hosts if h.strip()))
        if len(hosts) > 50:
            raise PolicyError("at most 50 SSH machines")
        for h in hosts:
            try:
                host, port = nft.ssh_entry(h)
            except ValueError as e:
                raise PolicyError(str(e)) from None
            if port in nft.SSH_PORTS_REFUSED:
                raise PolicyError(f"{h!r}: port {port} is the web or DNS, which the filter reads; "
                                  "it cannot be opened to a machine")
            kind = nft.ssh_entry_kind(host)
            if kind == "name":
                if not SSH_NAME_RE.fullmatch(host):
                    raise PolicyError(f"{h!r} is not a machine name, an address, a range or 'tailnet'")
            elif kind in ("v4", "v6"):
                net = ipaddress.ip_network(host, strict=False)
                if net.prefixlen == 0:
                    raise PolicyError("every address is the Anywhere switch, not a machine")
                if net.is_loopback:
                    raise PolicyError("this computer is not another machine")
        user = self._managed(uid)
        user.ssh_anywhere = bool(anywhere)
        user.ssh_hosts = hosts
        self._save_and_apply()
        return None

    def impl_GetTimeUsage(self):
        """Where every account stands today, keyed by uid, for the cards."""
        return GLib.Variant("(s)", (json.dumps(self.timekeeper.snapshot()),))

    def _my_time(self, user) -> dict:
        """The caller's own time limits and how much of today is left."""
        import time as time_mod

        keeper = getattr(self, "timekeeper", None)
        state = keeper.status_for(user.uid) if keeper is not None else None
        if state is None or user.admin:
            state = timelimits.status(user.time, 0) if not user.admin else {}
        grid = timelimits.grid(user.time)
        return {
            "admin": bool(user.admin),
            "limited": bool(not user.admin and timelimits.is_limited(user.time)),
            "daily_minutes": 0 if user.admin else timelimits.daily_minutes(user.time),
            "allowed": grid,
            "today": grid[time_mod.localtime().tm_wday],
            "used": int(state.get("used", 0)),
            "left": state.get("left"),
            "block_ends": state.get("block_ends"),
        }

    def impl_GetMyLayout(self, _uid: int):
        """The caller's own layout, for the sign-in helper.

        Any active local user may ask; an unmanaged account gets the
        default. The one setting a non-admin may read about themselves,
        and it says nothing about how they are filtered.
        """
        from .policy import DEFAULT_LAYOUT

        user = self.policy.user(_uid)
        layout = user.layout if user is not None else DEFAULT_LAYOUT
        return GLib.Variant("(s)", (layout,))

    def impl_SetMyLayout(self, layout: str, _uid: int):
        """The caller chooses their own desktop, from the Look app.

        The same preference an admin sets with SetLayout, open to any active
        local user for their own account: which shell draws the windows
        says nothing about how they are filtered. The uid comes from the
        bus, never from an argument, so nobody picks for anybody else.
        """
        return self.impl_SetLayout(_uid, layout)

    def impl_GetMyCompositor(self, _uid: int):
        """Which compositor the caller's advanced desktop runs on, for the
        Look app. An unmanaged account gets the default."""
        from .policy import DEFAULT_COMPOSITOR

        user = self.policy.user(_uid)
        compositor = user.compositor if user is not None else DEFAULT_COMPOSITOR
        return GLib.Variant("(s)", (compositor,))

    def impl_SetMyCompositor(self, compositor: str, _uid: int):
        """The caller picks the compositor their advanced desktop runs on.

        Like the layout, a preference and the caller's own: the uid comes
        from the bus. When the layout is advanced, the login screen is
        pointed at the new compositor's session; otherwise the choice waits
        until the person chooses advanced.
        """
        from .policy import COMPOSITORS

        if compositor not in COMPOSITORS:
            raise PolicyError(f"unknown compositor {compositor!r}")
        user = self._managed(_uid)
        previous = user.compositor
        user.compositor = compositor
        try:
            self._save_only()
        except Exception:
            user.compositor = previous
            raise
        if user.layout == "advanced":
            self._accounts_set_session(_uid, user.layout)
        log.info("uid %d advanced desktop compositor -> %s", _uid, compositor)
        return None

    def impl_SetMyKeyboard(self, files: dict, _uid: int):
        """The caller's own keyd files (~/.config/keyd/*.conf by name, not
        app.conf), sent by kosher-keyboard at sign-in and on every save.
        None at all means no remaps.

        Any active local user, for themselves only: the uid comes from the
        bus. The files are checked before keyd sees them (keyboard.py: a
        command() key runs as the person, never as root), and are in force
        only while that person's session is the one on the screen.
        """
        self.keyboards.set(_uid, dict(files), self._active_seat_uid())
        return None

    def impl_SetMyAppKeys(self, bindings: list, _uid: int):
        """keyd-application-mapper's bindings for the window in front, from
        the caller's own app.conf (through kosher-keyd-bind). Refused
        unless the caller's session is the one on the screen."""
        self.keyboards.bind(_uid, list(bindings), self._active_seat_uid())
        return None

    def impl_GetMySettings(self, _uid: int):
        """What applies to the CALLER's own account, read-only.

        The uid comes from the D-Bus connection, never from an argument, so
        this cannot be pointed at somebody else's account. Nothing here
        describes another user, the guardian, or the machine's current
        health — only the rules this person is living under.

        An unmanaged account (no policy entry) is reported honestly as
        unmanaged rather than being given a fabricated default, because
        "this account is not filtered" is exactly the thing someone needs
        to be told plainly.
        """
        from . import categories

        # effective_users, not user(): the guest is filtered like anybody
        # else and was being told it was not, because it is not in the
        # users list. What enforcement applies to is what this reports on.
        user = next((u for u in self.policy.effective_users() if u.uid == _uid), None)
        if user is None:
            return GLib.Variant("(s)", (json.dumps({
                "managed": False,
                "adblock": self.policy.adblock,
            }),))

        settings = {
            "managed": True,
            "username": user.username,
            "mode": user.mode,
            "admin": user.admin,
            "can_install_apps": user.can_install_apps,
            "app_access": appaccess.access_of(user),
            "blocked_app_kinds": [
                {"key": key, "label": appkinds.label(key)}
                for key in user.blocked_app_kinds if appkinds.is_kind(key)
            ],
            "blocked_apps": len(user.blocked_apps),
            "language_filter": user.language_filter,
            "adblock": self.policy.adblock,
            "blocked_categories": [
                {"key": key, "label": categories.CATEGORY_LABELS[key]}
                for key in user.blocked_categories
                if key in categories.CATEGORY_LABELS
            ],
        }
        # Only meaningful where pictures are actually judged; showing "all
        # pictures allowed" to a whitelist account would be misleading,
        # since the whitelist is what governs there.
        if user.mode in INSPECTED_MODES:
            settings["media_level"] = user.media_level
            settings["youtube"] = user.youtube
        if user.mode == "filtered" and user.calm:
            # The calmer sites (#179) work only through the proxy, so only
            # a filtered account is told about them.
            settings["calm"] = user.calm
        if user.mode == "whitelist":
            # The whitelist is already deliberately discoverable through
            # POM OS Search, so listing it here reveals nothing new and
            # answers the question this app exists to answer.
            settings["whitelist"] = sorted(user.whitelist)
        # A person who can see their own limit, and how much of today is
        # left, accepts a sign-out far more readily than one it ambushes.
        settings["time"] = self._my_time(user)
        return GLib.Variant("(s)", (json.dumps(settings),))

    def impl_ListProfiles(self):
        from . import profiles

        return GLib.Variant("(s)", (json.dumps(profiles.describe(self.policy.custom_profiles)),))

    def impl_SaveProfile(self, uid: int, label: str, description: str,
                         _guardian_pw: str):
        """Save an account's current settings as a group, and put it in.

        The everyday path to a good group: tune one account until it is
        right, save it, put the others in it. Saving a name that already
        exists is how a group is edited — and every account in the group
        takes the new settings, which is the point of a group over a
        one-time preset. (A failure part-way is put back by the dispatcher,
        which snapshots the policy before every call.)
        """
        from . import profiles

        user = self.policy.account(uid)
        if user is None:
            raise PolicyError(f"uid {uid} is not managed")
        if not label.strip():
            raise PolicyError("a group needs a name")
        if len(label.strip()) > 60:
            raise PolicyError("keep the group name under 60 characters")
        group = profiles.from_user(user, label, description)
        self.policy.custom_profiles = [
            c for c in self.policy.custom_profiles if c.get("key") != group.key
        ] + [profiles.to_dict(group)]
        if hasattr(user, "profile"):
            user.profile = group.key
        followed = 0
        for member in profiles.members(self.policy.users, group.key):
            if member is not user:
                profiles.apply(member, group)
                followed += 1
        if followed:
            self._save_and_apply()
        else:
            self._save_only()
        log.info("saved group %s from uid %d; %d other members updated",
                 group.key, uid, followed)
        return GLib.Variant("(s)", (group.key,))

    def impl_DeleteProfile(self, key: str, _guardian_pw: str):
        """Delete a group. Its members keep their settings and are simply
        in no group afterwards."""
        from . import profiles

        remaining = [c for c in self.policy.custom_profiles if c.get("key") != key]
        if len(remaining) == len(self.policy.custom_profiles):
            raise PolicyError(f"no group {key!r}")
        self.policy.custom_profiles = remaining
        for member in profiles.members(self.policy.users, key):
            member.profile = None
        self._save_only()
        return None

    def _save_only(self) -> None:
        """Persist and announce a policy change that alters no enforcement
        (a group saved or deleted, an account leaving one): no ruleset
        render, no proxy restart."""
        policy_mod.save(self.policy)
        if self.connection:
            self.connection.emit_signal(
                None, OBJECT_PATH, "org.kosherlinux.Daemon1.Profiles", "PolicyChanged",
                GLib.Variant("(i)", (self.policy.revision,)),
            )

    def impl_ApplyProfile(self, uid: int, profile_key: str, _guardian_pw: str):
        """Put an account in a group: it takes the group's settings and
        follows the group from then on. Also the way back for an account
        that has drifted. An empty key takes the account out of its group,
        leaving its settings as they are."""
        from . import profiles

        user = self.policy.account(uid)
        if user is None:
            raise PolicyError(f"uid {uid} is not managed")
        if not profile_key:
            if getattr(user, "profile", None):
                user.profile = None
                self._save_only()
            return None
        try:
            profile = profiles.get(profile_key, self.policy.custom_profiles)
        except KeyError as e:
            raise PolicyError(str(e)) from None
        profiles.apply(user, profile)
        if hasattr(user, "profile"):
            user.profile = profile_key
        self._save_and_apply()
        log.info("uid %d put in group %s", uid, profile_key)
        return None

    def impl_ListCategories(self):
        from . import categories as categories_mod

        bundle = categories_mod.load_any()
        present = bundle.categories
        return GLib.Variant("(s)", (json.dumps({
            "version": bundle.version,
            "source": bundle.source,
            "domains": len(bundle),
            # Only the user-facing set, in its defined order — never the raw
            # catalogue buckets. A labelled category with no domains in this
            # catalogue is still offered (a future or partial catalogue may
            # fill it); the UI can note it is empty.
            # Alphabetical by the label the person actually reads, so the
            # toggle list is scannable rather than in an internal order.
            "categories": [
                {"name": name,
                 "label": categories_mod.CATEGORY_LABELS[name],
                 "present": name in present}
                for name in sorted(
                    categories_mod.USER_FACING_CATEGORIES,
                    key=lambda n: categories_mod.CATEGORY_LABELS[n].lower())
            ],
        }),))

    def impl_SetBlockedCategories(self, uid: int, cats: list[str], _guardian_pw: str):
        user = self.policy.account(uid)
        if user is None:
            raise PolicyError(f"uid {uid} is not managed")
        user.blocked_categories = sorted(set(cats))
        self._save_and_apply()
        return None

    def impl_SetUrlRules(self, uid: int, rules_json: str, _guardian_pw: str):
        from .urlrules import parse_rules

        user = self.policy.account(uid)
        if user is None:
            raise PolicyError(f"uid {uid} is not managed")
        try:
            raw = json.loads(rules_json)
        except ValueError as e:
            raise PolicyError(f"rules are not valid JSON: {e}") from e
        parse_rules(raw)  # reject bad patterns before they reach the proxy
        user.rules = raw
        self._save_and_apply()
        return None

    @staticmethod
    def _new_user(uid: int, username: str, mode: str, custom=(),
                  admin: bool = False) -> UserPolicy:
        """A new account's starting settings.

        `mode` may name a group instead of a bare filter mode, which is
        what the admin app sends when the family has groups: creating an
        account and then setting eight things one at a time is how
        accounts end up half configured. A bare mode gets that kind of
        internet's complete default settings, for the same reason.
        """
        from . import profiles as profiles_mod

        user = UserPolicy(uid=uid, username=username, mode=mode)
        if mode in {p.key for p in profiles_mod.all_profiles(custom)}:
            profiles_mod.apply(user, profiles_mod.get(mode, custom))
            user.profile = mode
        elif admin and mode == "filtered":
            profiles_mod.apply(user, profiles_mod.ADMIN_DEFAULTS)
        else:
            profiles_mod.apply(user, profiles_mod.for_mode(mode))
        return user

    def impl_CreateUser(self, username: str, full_name: str, mode: str):
        import pwd

        from . import profiles as profiles_mod

        if mode not in MODES and mode not in {
                p.key for p in profiles_mod.all_profiles(self.policy.custom_profiles)}:
            raise PolicyError(f"unknown mode or group {mode!r}")
        # Everything that can be checked is checked BEFORE the account exists.
        # The account used to be created first and refused by the policy
        # afterwards, which left a user on the machine that nothing managed.
        if not re.fullmatch(policy_mod.USERNAME_PATTERN, username or ""):
            raise PolicyError(f"'{username}' is not a valid username: {policy_mod.USERNAME_RULE}")
        try:
            existing_uid = pwd.getpwnam(username).pw_uid
        except KeyError:
            pass
        else:
            if self.policy.user(existing_uid) is not None:
                raise PolicyError(f"'{username}' already exists and is already managed")
            raise PolicyError(
                f"'{username}' already exists — use Adopt Existing User to manage it"
            )
        uid = self._accounts_create_user(username, full_name)
        try:
            self.policy.users.append(
                self._new_user(uid, username, mode, self.policy.custom_profiles))
            self._save_and_apply()
        except Exception:
            # The policy would not take the account: undo the half we did,
            # so the machine is exactly as it was before the click.
            log.warning("could not manage new account %s; removing it again", username)
            try:
                self._accounts_delete_user(uid)
            except Exception:  # noqa: BLE001 - report the original failure
                log.exception("could not remove the half-created account %s", username)
            raise
        return GLib.Variant("(i)", (uid,))

    def impl_SetGuestConfig(self, enabled: bool, mode: str, whitelist: list[str], _guardian_pw: str):
        import pwd
        import shutil

        from . import profiles as profiles_mod

        # A group key or a bare kind of internet; either way the guest gets
        # the complete settings that go with it. Without this the guest was
        # the one account with no picture, language or YouTube settings at
        # all — a hole in exactly the account nobody is watching.
        custom = self.policy.custom_profiles
        if mode in {p.key for p in profiles_mod.all_profiles(custom)}:
            profile = profiles_mod.get(mode, custom)
        elif mode in MODES:
            profile = profiles_mod.for_mode(mode)
        else:
            raise PolicyError(f"unknown mode or group {mode!r}")
        g = self.policy.guest
        profiles_mod.apply(g, profile)
        mode = profile.mode
        if enabled:
            try:
                uid = pwd.getpwnam(policy_mod.GUEST_USERNAME).pw_uid
            except KeyError:
                res = subprocess.run(
                    ["useradd", "-m", "-c", "Guest", policy_mod.GUEST_USERNAME],
                    capture_output=True, text=True,
                )
                if res.returncode != 0:
                    raise PolicyError(f"could not create guest account: {res.stderr.strip()}")
                uid = pwd.getpwnam(policy_mod.GUEST_USERNAME).pw_uid
            # Passwordless login; data is wiped after every sign-out by the
            # GDM PostSession hook, and right now for a clean start.
            subprocess.run(["passwd", "-d", policy_mod.GUEST_USERNAME], capture_output=True)
            subprocess.run(["passwd", "-u", policy_mod.GUEST_USERNAME], capture_output=True)
            home = Path(f"/home/{policy_mod.GUEST_USERNAME}")
            if home.exists():
                shutil.rmtree(home)
            subprocess.run(["mkhomedir_helper", policy_mod.GUEST_USERNAME], capture_output=True)
            g.uid = uid
        else:
            subprocess.run(["passwd", "-l", policy_mod.GUEST_USERNAME], capture_output=True)
        g.enabled = enabled
        g.mode = mode
        g.whitelist = sorted(set(whitelist))
        self._save_and_apply()
        return None

    def impl_AdoptUser(self, username: str, mode: str):
        """Bring an EXISTING system user under filter management."""
        import pwd

        from . import profiles as profiles_mod

        if mode not in MODES and mode not in {
                p.key for p in profiles_mod.all_profiles(self.policy.custom_profiles)}:
            raise PolicyError(f"unknown mode or group {mode!r}")
        try:
            uid = pwd.getpwnam(username).pw_uid
        except KeyError:
            raise PolicyError(f"no such user {username!r}") from None
        if uid < 1000:
            raise PolicyError("cannot manage system accounts")
        if self.policy.user(uid) is not None:
            raise PolicyError(f"{username} is already managed")
        self.policy.users.append(self._new_user(uid, username, mode, self.policy.custom_profiles))
        self._save_and_apply()
        return GLib.Variant("(i)", (uid,))

    def impl_SetUserAdmin(self, uid: int, admin: bool, _guardian_pw: str):
        """Make an account an administrator, or stop it being one.

        There was no way to do this at all: the first admin is created
        during setup and a second parent could never be made one
        afterwards, which is a strange thing for a product whose whole
        model is two parents sharing control.

        Guardian-gated, because promoting somebody is a filter change with
        an extra step — an administrator can change every other setting.
        """
        user = self._managed(uid)
        if not admin:
            self._refuse_if_guardian(user, "stop being an administrator")
        if not admin and user.admin:
            others = [u for u in self.policy.users if u.admin and u.uid != uid]
            if not others:
                # Nobody left who could undo it, including this. The
                # machine would need reinstalling.
                raise PolicyError(
                    "this is the only administrator; make somebody else an "
                    "administrator first")
        user.admin = bool(admin)
        action = "-aG" if admin else "-rG"
        result = subprocess.run(["usermod", action, "kosher-admin",
                                 user.username], capture_output=True, text=True)
        if result.returncode != 0:
            raise PolicyError(
                f"could not change group membership: {result.stderr.strip()}")
        self._save_and_apply()
        log.info("%s is %san administrator", user.username,
                 "" if admin else "no longer ")
        return None

    def _refuse_if_guardian(self, user: UserPolicy, what: str) -> None:
        """An account in a guardian arrangement keeps its place until the
        arrangement is ended: without the guardian nobody could approve
        anything again, and without the guarded administrator the setting
        would name an account that is not there."""
        for g in self.policy.guards:
            if user.uid == g["guardian"]:
                other = self._name_of(g["guarded"])
                raise PolicyError(
                    f"{user.username} is {other}'s guardian and cannot {what}. "
                    "Change or turn off the guardian first")
            if user.uid == g["guarded"]:
                other = self._name_of(g["guardian"])
                raise PolicyError(
                    f"{user.username} has {other} as guardian and cannot {what}. "
                    "Change or turn off the guardian first")

    def _name_of(self, uid: int) -> str:
        user = self.policy.user(uid)
        return user.username if user is not None else f"uid {uid}"

    def impl_RemoveUser(self, uid: int):
        user = self.policy.user(uid)
        if user is None:
            raise PolicyError(f"uid {uid} is not managed")
        self._refuse_if_guardian(user, "be removed")
        if user.admin and not [u for u in self.policy.users
                               if u.admin and u.uid != uid]:
            raise PolicyError(
                "this is the only administrator; the computer would have "
                "nobody who could change anything")
        # Its Syncthing service runs as the account: stopped, and its unit
        # and launcher taken away, before the account goes.
        try:
            syncthing.forget(user.username)
        except syncthing.SyncthingError as e:
            raise PolicyError(f"could not stop {user.username}'s Syncthing: {e}") from e
        self._accounts_delete_user(uid)
        self.policy.users.remove(user)
        self._save_and_apply()
        return None

    def impl_ResetPassword(self, uid: int):
        """Let a supervised account choose a new password at its next sign-in.

        Not "set the password to something": nobody should hand a person a
        password somebody else has read, and a parent who could set one
        could also sign in as their child. accountsservice calls this mode
        SET_AT_LOGIN, and it is how every account here starts life — the
        login screen asks for a new password and the account belongs to the
        person again. A forgotten password was otherwise the end of the
        account: there is no root on this machine to reset it with.

        An administrator's password is their own. Resetting one from here
        would be the way to take over the other parent's account, so it is
        refused; an administrator changes theirs in Settings.
        """
        user = self.policy.user(uid)
        if user is None:
            raise PolicyError(f"uid {uid} is not managed")
        if user.admin:
            raise PolicyError(
                f"{user.username} is an administrator, and an administrator "
                "changes their own password in Settings")
        self.connection.call_sync(
            "org.freedesktop.Accounts", self._accounts_user_path(uid),
            "org.freedesktop.Accounts.User", "SetPasswordMode",
            GLib.Variant("(i)", (1,)),  # 1 = SET_AT_LOGIN
            None, Gio.DBusCallFlags.NONE, -1, None,
        )
        log.info("password reset for uid %d; a new one is chosen at sign-in", uid)
        return None

    def _accounts_user_path(self, uid: int) -> str:
        return self.connection.call_sync(
            "org.freedesktop.Accounts", "/org/freedesktop/Accounts",
            "org.freedesktop.Accounts", "FindUserById",
            GLib.Variant("(x)", (uid,)),
            GLib.VariantType("(o)"), Gio.DBusCallFlags.NONE, -1, None,
        )[0]

    def _accounts_create_user(self, username: str, full_name: str) -> int:
        # accountsservice: CreateUser(name, fullname, accountType=0 standard)
        path = self.connection.call_sync(
            "org.freedesktop.Accounts", "/org/freedesktop/Accounts",
            "org.freedesktop.Accounts", "CreateUser",
            GLib.Variant("(ssi)", (username, full_name, 0)),
            GLib.VariantType("(o)"), Gio.DBusCallFlags.NONE, -1, None,
        )[0]
        # A fresh accountsservice user has a LOCKED password, and GDM hides
        # locked accounts. "Set password at first login" (what GNOME Settings
        # does) unlocks it, shows it on the login screen, and lets the person
        # choose their own password on first sign-in.
        self.connection.call_sync(
            "org.freedesktop.Accounts", path,
            "org.freedesktop.Accounts.User", "SetPasswordMode",
            GLib.Variant("(i)", (1,)),  # 1 = SET_AT_LOGIN
            None, Gio.DBusCallFlags.NONE, -1, None,
        )
        uid = self.connection.call_sync(
            "org.freedesktop.Accounts", path,
            "org.freedesktop.DBus.Properties", "Get",
            GLib.Variant("(ss)", ("org.freedesktop.Accounts.User", "Uid")),
            GLib.VariantType("(v)"), Gio.DBusCallFlags.NONE, -1, None,
        ).unpack()[0]  # (v) unpacks recursively -> plain int
        return int(uid)

    def _accounts_delete_user(self, uid: int) -> None:
        self.connection.call_sync(
            "org.freedesktop.Accounts", "/org/freedesktop/Accounts",
            "org.freedesktop.Accounts", "DeleteUser",
            GLib.Variant("(xb)", (uid, True)),
            None, Gio.DBusCallFlags.NONE, -1, None,
        )

    # Which login-screen session each layout lives in. The classic and
    # tiling layouts are both GNOME (the difference is applied inside the
    # session by kosher-layout); the advanced layout is its own session,
    # one per compositor, named after its wayland-sessions file. The
    # advanced entry is the default compositor's.
    LAYOUT_SESSIONS = {"classic": "gnome", "tiling": "gnome", "advanced": "niri"}
    COMPOSITOR_SESSIONS = {"niri": "niri", "hyprland": "hyprland", "umbriel": "umbriel"}

    def _session_for(self, uid: int, layout: str) -> str:
        if layout == "advanced":
            user = self.policy.user(uid)
            if user is not None:
                return self.COMPOSITOR_SESSIONS.get(user.compositor,
                                                    self.LAYOUT_SESSIONS[layout])
        return self.LAYOUT_SESSIONS[layout]

    def _accounts_set_session(self, uid: int, layout: str) -> None:
        """Make the login screen default this account to the right session.

        GDM remembers a per-user session in accountsservice and preselects
        it; without this the person who was given the advanced layout would
        have to find the gear menu on the login screen and know what to pick.
        A failure here is logged, not raised: the layout is saved already
        and the session can still be picked by hand.
        """
        session = self._session_for(uid, layout)
        if self.connection is None:
            return
        try:
            path = self.connection.call_sync(
                "org.freedesktop.Accounts", "/org/freedesktop/Accounts",
                "org.freedesktop.Accounts", "FindUserById",
                GLib.Variant("(x)", (uid,)),
                GLib.VariantType("(o)"), Gio.DBusCallFlags.NONE, -1, None,
            )[0]
            for method, value in (("SetSessionType", "wayland"),
                                  ("SetSession", session)):
                self.connection.call_sync(
                    "org.freedesktop.Accounts", path,
                    "org.freedesktop.Accounts.User", method,
                    GLib.Variant("(s)", (value,)),
                    None, Gio.DBusCallFlags.NONE, -1, None,
                )
        except GLib.Error as e:
            log.warning("could not set uid %d's login session to %s: %s",
                        uid, session, e.message)

    # ---- Apps ------------------------------------------------------------

    def impl_ListCatalog(self):
        return GLib.Variant("(s)", (json.dumps(apps.load_catalog()),))

    def impl_ListInstalled(self, *, _uid: int):
        # For the uid on the connection: a nixpkgs app lives in one
        # account's profile and is installed for nobody else.
        return GLib.Variant("(as)", (sorted(apps.installed_refs(_uid)),))

    def impl_ListInstalledDetails(self):
        return GLib.Variant("(s)", (json.dumps(apps.installed_details()),))

    def impl_ListMyInstalledDetails(self, *, _uid: int):
        # The Store's Installed shelf, for the uid on the connection: no
        # names of who installed what, and no other account's own apps.
        return GLib.Variant("(s)", (json.dumps(apps.installed_details_for(_uid)),))

    def impl_SetUserApps(self, uid: int, refs: list[str]):
        """Restrict which installed apps a user may run (empty = all)."""
        user = self.policy.user(uid)
        if user is None:
            raise PolicyError(f"uid {uid} is not managed")
        user.apps = sorted(set(refs))
        self._save_and_apply()  # re-applies malcontent filters
        return None

    def impl_ListStoreApps(self, *, _uid: int):
        """What the Store shows the caller — decided here, for the uid on
        the connection, so an account sees exactly what kosherd would
        install for it and nothing it would refuse."""
        store = apps.store_apps(self._account_for(_uid),
                                off=self.policy.switched_off_apps())
        if not store["ready"]:
            # Somebody has the Store open and there is nothing to show
            # them yet: go and look now rather than at the next tick.
            self._warm_app_index()
        return GLib.Variant("(s)", (json.dumps(store),))

    def impl_SetUserAppAccess(self, uid: int, access_key: str, _guardian_pw: str):
        if access_key not in appaccess.APP_ACCESS:
            raise PolicyError(f"unknown app access {access_key!r}")
        user = self.policy.user(uid)
        if user is None:
            raise PolicyError(f"uid {uid} is not managed")
        user.app_access = access_key
        self._save_and_apply()  # re-judges which installed apps they may run
        return None

    def impl_SetUserBlockedAppKinds(self, uid: int, kinds: list[str], _guardian_pw: str):
        unknown = [k for k in kinds if not appkinds.is_kind(k)]
        if unknown:
            raise PolicyError(f"unknown kind of app: {', '.join(unknown)}")
        user = self.policy.user(uid)
        if user is None:
            raise PolicyError(f"uid {uid} is not managed")
        user.blocked_app_kinds = sorted(set(kinds))
        self._save_and_apply()
        return None

    def impl_SetUserBlockedApps(self, uid: int, refs: list[str], _guardian_pw: str):
        user = self.policy.user(uid)
        if user is None:
            raise PolicyError(f"uid {uid} is not managed")
        user.blocked_apps = sorted({r.strip() for r in refs if r.strip()})
        self._save_and_apply()
        return None

    def impl_InstallApp(self, ref: str, *, _uid: int):
        account = self._account_for(_uid)
        if _uid != 0 and not account.can_install_apps:
            raise PolicyError("app installation is turned off for this user")
        self._install_for(account, _uid, ref)
        return None

    def impl_InstallAppFor(self, uid: int, ref: str):
        """An administrator installs an app for an account: the same rule
        as the account asking for itself, judged for that account. What
        makes it worth having: a nixpkgs app goes into one account's own
        profile, so there is no other way to put a tool on a child's
        account from the admin's chair — and no way to do it at all from
        a shell or a test, since the Store's own action is answered only
        for the person at the keyboard."""
        account = self.policy.user(uid)
        if account is None:
            raise PolicyError(f"uid {uid} is not managed")
        # The account's own limits hold whoever asks (#124): an install
        # "for" an account that may not install is still an install on it.
        if not account.can_install_apps:
            raise PolicyError(f"{account.username} may not have apps installed; "
                              "switch 'Can install apps' on first")
        self._install_for(account, uid, ref)
        return None

    def _install_for(self, account, uid: int, ref: str) -> None:
        import pwd

        approved = apps.load_catalog().get("apps", [])
        approved_refs = {a["ref"] for a in approved}

        def permit(r: str) -> str | None:
            reason = appaccess.decide(account, self._app_entry(r, approved), approved_refs,
                                      self.policy.switched_off_apps())
            return None if reason is None else appaccess.REASONS[reason]

        self.app_manager.install(ref, permit=permit, uid=uid,
                                 as_root=not getattr(account, "developer_tools", False))
        try:
            username = pwd.getpwuid(uid).pw_name
        except KeyError:
            username = str(uid)
        apps.record_install(ref, uid, username)

    def _developer(self, uid: int) -> bool:
        """Has this account developer tools (#123)? Decides whether a nixpkgs
        action runs as the account or as root into its profile."""
        account = self.policy.user(uid)
        return bool(getattr(account, "developer_tools", False)) if account else False

    def _nix_owner(self, ref: str, _uid: int, *, others: bool = False) -> int:
        """Whose profile a nixpkgs app is acted on in: the caller's when it
        is there. Only an administrator's remove (`others`) may fall back
        to the account the ledger says asked for it — an update is open to
        every account and must never land in another account's profile
        (#124)."""
        if _uid > 0 and ref in apps.accountapps.installed(_uid):
            return _uid
        if _uid > 0 and not others:
            raise PolicyError(f"{ref} is not installed for your account")
        owner = apps._load_ledger().get(ref, {}).get("uid", -1)
        if owner is None or owner < 0:
            raise PolicyError(f"{ref} is not installed for any account")
        return owner

    def _nix_updates_known(self) -> dict[int, list[dict]]:
        """What the last check found for each account's nixpkgs apps.
        Finding out means evaluating nixpkgs, seconds of work and the
        channel's news from the network, so only CheckAppUpdates does it;
        ListAppUpdates, which the Store reads when it opens, answers from
        here."""
        return self.__dict__.setdefault("_nix_updates", {})

    def _check_nix_updates(self, uid: int) -> list[dict]:
        """The Store's nixpkgs apps in the caller's own profile that the
        channel has a newer build of (nixapps.updates): kept for
        ListAppUpdates and UpdateAllApps until the next check."""
        if uid <= 0:
            return []
        refs = {r for r in apps.accountapps.installed(uid) if apps.nixapps.is_nix(r)}
        names = {a["ref"]: a.get("name") or "" for a in apps.load_catalog().get("apps", [])}
        found = apps.nixapps.updates(uid, refs, names, as_root=not self._developer(uid))
        self._nix_updates_known()[uid] = found
        return found

    def _forget_nix_update(self, uid: int, ref: str) -> None:
        known = self._nix_updates_known().get(uid)
        if known:
            known[:] = [u for u in known if u["ref"] != ref]

    def impl_ListAppUpdates(self, *, _uid: int):
        try:
            found = apps.available_updates()
        except Exception as e:  # noqa: BLE001 - "could not look" is an empty list, said
            log.warning("could not list app updates: %s", e)
            found = []
        found += self._nix_updates_known().get(_uid, [])
        return GLib.Variant("(s)", (json.dumps(found),))

    def impl_CheckAppUpdates(self, *, _uid: int):
        """Fetch the remote's news first, then list what can be updated:
        Flathub's for every Flatpak, nixpkgs' for the caller's own apps.

        Slower than ListAppUpdates — it goes to the network — which is why
        it is what a person asks for by pressing a button, and the cheap
        one is what the store reads when it opens.
        """
        try:
            found = apps.refresh_updates()
        except Exception as e:  # noqa: BLE001 - "could not look" is an empty list, said
            log.warning("could not check for app updates: %s", e)
            found = []
        try:
            found += self._check_nix_updates(_uid)
        except Exception as e:  # noqa: BLE001 - nix could not say; the Flatpaks still can
            log.warning("could not check nixpkgs apps of uid %d for updates: %s", _uid, e)
        return GLib.Variant("(s)", (json.dumps(found),))

    def impl_UpdateApp(self, ref: str, *, _uid: int):
        """Update one installed app. Not gated on can_install_apps: an
        update widens nothing, and a newer build of an approved app is the
        safer one to be running."""
        if apps.accountapps.is_account_app(ref):
            owner = self._nix_owner(ref, _uid)
            self.app_manager.update(ref, uid=owner, as_root=not self._developer(owner))
            self._forget_nix_update(owner, ref)
        else:
            self.app_manager.update(ref)
        return None

    def impl_UpdateAllApps(self, *, _uid: int):
        """Every Flatpak with a newer build, and the caller's own nixpkgs
        apps the last check found newer builds of."""
        queued = 0
        pending = self.app_manager.pending
        for entry in apps.available_updates():
            if entry["ref"] in pending:
                continue
            try:
                self.app_manager.update(entry["ref"])
                queued += 1
            except apps.AppError as e:
                log.warning("could not queue %s: %s", entry["ref"], e)
        for entry in list(self._nix_updates_known().get(_uid, [])):
            if entry["ref"] in pending:
                continue
            try:
                self.app_manager.update(entry["ref"], uid=_uid, as_root=not self._developer(_uid))
                self._forget_nix_update(_uid, entry["ref"])
                queued += 1
            except apps.AppError as e:
                log.warning("could not queue %s: %s", entry["ref"], e)
        return GLib.Variant("(i)", (queued,))

    def impl_ListUnusedApps(self):
        """Runtimes no installed app needs any more, and what they take:
        what the Store offers to free (#115)."""
        return GLib.Variant("(s)", (json.dumps(apps.unused_refs()),))

    def impl_RemoveUnusedApps(self):
        """Remove them, as a queued job the Store watches under
        apps.CLEANUP_REF. Answers what was there to remove: a count and
        the bytes, so the caller can say "freeing 1.2 GB" or "nothing to
        remove" at once."""
        leftovers = apps.unused_refs()
        if leftovers:
            self.app_manager.remove_unused()
        summary = {"count": len(leftovers), "size": sum(r["size"] for r in leftovers)}
        return GLib.Variant("(s)", (json.dumps(summary),))

    def impl_RemoveApp(self, ref: str, *, _uid: int):
        if apps.accountapps.is_account_app(ref):
            owner = self._nix_owner(ref, _uid, others=True)
            self.app_manager.remove(ref, uid=owner, as_root=not self._developer(owner))
        else:
            self.app_manager.remove(ref)
        apps.forget_install(ref)
        return None

    def impl_SearchApps(self, query: str):
        return GLib.Variant("(s)", (json.dumps(apps.search_remote(query)),))

    def impl_ApproveApp(self, ref: str, name: str, summary: str):
        apps.approve(ref, name, summary)
        return None

    def impl_UnapproveApp(self, ref: str):
        apps.unapprove(ref)
        return None

    def impl_SetUserAppApproval(self, uid: int, ref: str, approved: bool, _guardian_pw: str):
        """Approve an app for one account (#213): the apps in
        appaccess.INDIVIDUAL_APPROVAL, which a supervised account may have
        only this way. Guardian-gated like a filter change: Syncthing
        approved is files from paired devices that never pass the filter,
        and ports let out for its service. Taking the approval away stops
        the service (apply) and closes the ports; the app and its folders
        stay until someone removes it."""
        if ref not in appaccess.INDIVIDUAL_APPROVAL:
            raise PolicyError(f"{ref} is approved for the whole computer, not per account")
        user = self.policy.user(uid)
        if user is None:
            raise PolicyError(f"uid {uid} is not managed")
        if approved and ref in self.policy.switched_off_apps():
            raise PolicyError("Syncthing is switched off on this computer; turn it on "
                              "under Advanced first")
        refs = set(user.approved_apps)
        (refs.add if approved else refs.discard)(ref)
        user.approved_apps = sorted(refs)
        self._save_and_apply()
        return None

    def impl_SetSyncthingLan(self, uid: int, enabled: bool, _guardian_pw: str):
        """May devices on the home network connect to this account's
        Syncthing directly? Off by default. On, the firewall accepts
        Syncthing's ports from the LAN ranges, into its service only."""
        user = self.policy.user(uid)
        if user is None:
            raise PolicyError(f"uid {uid} is not managed")
        user.syncthing_lan = bool(enabled)
        self._save_and_apply()
        return None

    def impl_SetSyncthingEnabled(self, enabled: bool, _guardian_pw: str):
        """Syncthing for the whole computer (#220). Off, the Store does not
        offer it, nobody can be allowed it, and apply stops every account's
        service and closes its ports. The installs, the approvals and the
        accounts' folders stay, so switching it on again starts them where
        they were."""
        self.policy.syncthing = bool(enabled)
        self._save_and_apply()
        return None

    def impl_SetUserCanInstall(self, uid: int, can_install: bool):
        user = self.policy.user(uid)
        if user is None:
            raise PolicyError(f"uid {uid} is not managed")
        user.can_install_apps = can_install
        self._save_and_apply()
        return None

    # -- app job callbacks (worker threads -> main loop -> D-Bus signals) --

    def _emit_app_signal(self, name: str, signature: str, args: tuple) -> None:
        def emit():
            if self.connection:
                self.connection.emit_signal(
                    None, OBJECT_PATH, "org.kosherlinux.Daemon1.Apps", name,
                    GLib.Variant(signature, args),
                )
            return False

        GLib.idle_add(emit)

    def _on_app_progress(self, ref: str, percent: int, status: str) -> None:
        self._emit_app_signal("AppProgress", "(sis)", (ref, percent, status))

    def _on_app_finished(self, ref: str, ok: bool, error: str) -> None:
        if ok:
            GLib.idle_add(lambda: (self._apply_mct(), False)[1])
            if ref in onepassword.REFS:
                # Installed, updated or removed: the copies follow (#234).
                self._refresh_onepassword(force=True)
        self._emit_app_signal("AppFinished", "(sbs)", (ref, ok, error))

    def _refresh_onepassword(self, force: bool = False) -> bool:
        """Keep 1Password's setgid copies in /run/wrappers/bin (op, and the
        browser helper) in step with who has 1Password (#234), in a thread:
        building them may fetch them. Without `force`, copies already as
        they should be are left alone, so the periodic check costs a look
        at the profiles and nothing more. Returns True to stay on a GLib
        timer."""
        def work() -> None:
            try:
                by_uid = onepassword.accounts_installed()
                if not force and onepassword.in_step(by_uid):
                    return
                onepassword.refresh(by_uid)
            except Exception:  # noqa: BLE001 - never worth the daemon
                log.exception("1password: could not put the wrappers in step")

        threading.Thread(target=work, name="1password-op", daemon=True).start()
        return True

    # ---- System ----------------------------------------------------------

    # The services whose journal an administrator may read. Nobody on a
    # POM OS machine has root, so "look at the log" needs a door here.
    LOGGED_UNITS = ("kosher-mitm", "kosherd", "kosher-dns")

    def impl_FilterLog(self, lines: int):
        """The filter's recent journal lines, for an administrator.

        There is no sudo on the machine, so the person asked to "check the
        log" could not; this reads it for them. Read-only, and only the
        filter's own units — not the whole journal.
        """
        count = max(1, min(int(lines) or 200, 2000))
        argv = ["journalctl", "--no-pager", "-o", "short-iso", "-n", str(count)]
        for unit in self.LOGGED_UNITS:
            argv += ["-u", unit]
        res = subprocess.run(argv, capture_output=True, text=True)
        text = res.stdout if res.returncode == 0 else (res.stderr or res.stdout)
        return GLib.Variant("(s)", (text,))

    def impl_CheckUpdate(self):
        """Is there a newer image, and which version is it: JSON with
        `available`, `version`, `channel`, `image`, `digest` and bootc's
        own words in `raw` (see updates.parse_check)."""
        from . import updates

        res = self._bootc("upgrade", "--check")
        # bootc says "no changes" for an image it already holds, which after
        # a rollback is the newest one (#112): judge against what is
        # running, and say where an already-downloaded newest version sits.
        deployment = self._deployment()
        image = ((deployment.get("staged") or {}).get("image")
                 or (deployment.get("booted") or {}).get("image"))
        info = updates.judge_check(res.returncode, res.stdout, res.stderr, deployment,
                                   updates.inspect_registry(image))
        return GLib.Variant("(s)", (json.dumps(info),))

    def impl_ApplyUpdate(self):
        """Start the update and return at once.

        bootc pulls gigabytes; a call that blocked for that long left the
        admin app with a dead button and no way to tell "still going" from
        "hung". The pull runs in a thread and reports on the System
        interface's UpdateProgress signal, then UpdateFinished — including
        failure, which used to be this method's error and is now a signal
        like the rest, so a client that has stopped waiting still hears it.
        """
        from . import updates

        self._refuse_if_updating()
        # A deployment installed without signature verification (the
        # installer's doing) is switched onto its own image with the
        # policy enforced: this update and every later one is verified.
        booted = self._deployment().get("booted") or {}
        argv = updates.upgrade_argv(booted.get("image"), bool(booted.get("verified")))
        if argv[1] == "switch":
            log.info("first verified update: %s", " ".join(argv))
        self._update_thread = updates.run_upgrade(self._on_update_progress,
                                                  self._on_update_finished, argv=argv)
        return None

    def impl_ListChannels(self):
        """Which update channels exist, which one this machine follows, and
        what each one would switch it to (see updates.describe_channels)."""
        from . import updates

        deployment = self._deployment()
        booted = deployment.get("booted") or {}
        staged = deployment.get("staged") or {}
        return GLib.Variant("(s)", (json.dumps(updates.describe_channels(
            booted.get("image"), staged.get("image"))),))

    def impl_SetChannel(self, channel: str, _guardian_pw: str = ""):
        """Follow a different channel from now on.

        `bootc switch` onto the other tag of the same repository: the same
        pull as an update, staged for the next restart, with the files and
        settings on the machine untouched. It reports on the same
        UpdateProgress/UpdateFinished signals, because to the person
        watching it is the same wait.

        Guardian-gated, unlike an update. Moving a family computer onto
        edge puts it on builds nobody has tried yet, which is the kind of
        decision the second password exists to need agreement for — and
        the machine's own repository is kept, so this can never point it
        somewhere else.
        """
        from . import updates

        channel = str(channel or "").strip().lower()
        self._refuse_if_updating()
        booted = (self._deployment().get("booted") or {})
        if booted.get("channel") == channel:
            raise PolicyError(f"this computer already follows the {channel} channel")
        try:
            target = updates.switch_target(booted.get("image") or "", channel)
        except ValueError as e:
            raise PolicyError(str(e)) from e
        log.info("switching to the %s channel: %s", channel, target)
        self._update_thread = updates.run_switch(
            target, self._on_update_progress, self._on_update_finished)
        return None

    def _updating(self) -> bool:
        """Is a download holding bootc's lock: an update or channel switch
        this daemon started, or Fedora's timer doing its own?"""
        thread = getattr(self, "_update_thread", None)
        # The download's own thread, once bootc has finished, reads the
        # status to see what it staged; it is not waiting on itself.
        if (thread is not None and thread.is_alive()
                and thread is not threading.current_thread()):
            return True
        try:
            res = subprocess.run(["systemctl", "is-active", BOOTC_TIMER_SERVICE],
                                 capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return False
        return (res.stdout or "").strip() in ("active", "activating", "reloading")

    def _refuse_if_updating(self) -> None:
        if self._updating():
            raise PolicyError(UPDATE_BUSY)

    def _bootc(self, *args: str):
        """Run one short bootc command. Refuses rather than waiting while a
        download holds the lock, and gives up after BOOTC_TIMEOUT."""
        self._refuse_if_updating()
        argv = ["bootc", *args]
        try:
            return subprocess.run(argv, capture_output=True, text=True,
                                  timeout=BOOTC_TIMEOUT.get(args[0], 120))
        except subprocess.TimeoutExpired as e:
            log.warning("%s did not answer in %ss", " ".join(argv), e.timeout)
            raise PolicyError("The update system did not answer in time. Try "
                              "again in a few minutes, or restart the computer "
                              "if it keeps happening.") from e

    def _emit_system_signal(self, name: str, signature: str, args: tuple) -> None:
        def emit():
            if self.connection:
                self.connection.emit_signal(
                    None, OBJECT_PATH, "org.kosherlinux.Daemon1.System", name,
                    GLib.Variant(signature, args),
                )
            return False

        GLib.idle_add(emit)

    def _on_update_progress(self, percent: int, status: str) -> None:
        self._emit_system_signal("UpdateProgress", "(is)", (int(percent), str(status)))

    def _on_update_finished(self, ok: bool, error: str) -> None:
        trying, self._trying = getattr(self, "_trying", False), False
        if not ok:
            log.error("update failed: %s", error)
        elif trying:
            # A build somebody asked to try: they are waiting for it, so it
            # gets the pop-up as well as the mark, notices on or not.
            self._sync_pending(announce=True, always=True)
        else:
            # Downloaded by hand (or a channel switch): the mark in the
            # panel shows for everyone, without the pop-up.
            self._sync_pending()
        self._emit_system_signal("UpdateFinished", "(bs)", (bool(ok), str(error)))

    # ---- automatic updates (#19, updates.py) -----------------------------

    def impl_SetAutoUpdates(self, schedule: str, notify: bool):
        """How often this computer fetches updates on its own, and whether
        the people signed in get a notice when one is ready.

        The timer is changed first and the policy saved after; a save that
        fails puts the timer back, so a refused change leaves nothing
        behind (the dispatcher puts the in-memory policy back)."""
        from .policy import AUTO_UPDATE_SCHEDULES

        schedule = str(schedule or "").strip().lower()
        if schedule == "every-2-weeks":
            schedule = "biweekly"
        if schedule not in AUTO_UPDATE_SCHEDULES:
            raise PolicyError(f"unknown schedule: {schedule!r} (one of "
                              f"{', '.join(AUTO_UPDATE_SCHEDULES)})")
        before = self.policy.auto_updates
        self._apply_auto_timer(schedule)
        self.policy.auto_updates = schedule
        self.policy.update_notify = bool(notify)
        try:
            policy_mod.save(self.policy)
        except Exception:
            try:
                self._apply_auto_timer(before)
            except PolicyError:
                log.exception("could not put the automatic update timer back")
            raise
        if self.connection:
            self.connection.emit_signal(
                None, OBJECT_PATH, "org.kosherlinux.Daemon1.Profiles", "PolicyChanged",
                GLib.Variant("(i)", (self.policy.revision,)))
        log.info("automatic updates: %s, notices %s", schedule, "on" if notify else "off")
        return None

    def _apply_auto_timer(self, schedule: str) -> None:
        """Start or stop kosher-auto-update.timer to match the schedule."""
        from . import updates

        on = schedule in updates.SCHEDULE_DAYS
        argv = ["systemctl", "enable" if on else "disable", "--now", updates.AUTO_TIMER]
        try:
            res = subprocess.run(argv, capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.SubprocessError) as e:
            raise PolicyError(f"could not {argv[1]} the update timer: {e}") from e
        if res.returncode != 0:
            raise PolicyError(f"could not {argv[1]} the update timer: "
                              f"{(res.stderr or res.stdout).strip()}")

    def impl_AutoUpdateStatus(self):
        """The schedule, the notice switch, and how the last automatic run
        went: `last_success`, `last_attempt`, `last_error`, `next_due`."""
        from . import updates

        state = updates.load_state()
        schedule = self.policy.auto_updates
        return GLib.Variant("(s)", (json.dumps({
            "schedule": schedule,
            "notify": self.policy.update_notify,
            "last_success": state.get("last_success"),
            "last_attempt": state.get("last_attempt"),
            "last_error": state.get("last_error"),
            "next_due": updates.next_due(schedule, state.get("last_success")),
            "pending": (updates.pending_update(state, updates.boot_id())
                        if updates.staged_on_disk() else None),
        }),))

    def _apply_app_update_timer(self, schedule: str) -> None:
        from . import appupdates, updates

        verb = "enable" if schedule in updates.SCHEDULE_DAYS else "disable"
        try:
            res = subprocess.run(["systemctl", verb, "--now", appupdates.TIMER],
                                 capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.SubprocessError) as e:
            raise PolicyError(f"could not {verb} the app update timer: {e}") from e
        if res.returncode:
            raise PolicyError(f"could not {verb} the app update timer: "
                              f"{(res.stderr or res.stdout).strip()}")

    def impl_SetAutoAppUpdates(self, schedule: str, mode: str):
        from . import appupdates

        if schedule not in policy_mod.AUTO_UPDATE_SCHEDULES or mode not in appupdates.MODES:
            raise PolicyError("choose a known app update schedule and update or notify")
        before = (self.policy.app_update_schedule, self.policy.app_update_mode)
        try:
            self._apply_app_update_timer(schedule)
            self.policy.app_update_schedule, self.policy.app_update_mode = schedule, mode
            policy_mod.save(self.policy)
        except Exception:
            self.policy.app_update_schedule, self.policy.app_update_mode = before
            try:
                self._apply_app_update_timer(before[0])
            except PolicyError:
                log.exception("could not restore the app update timer")
            raise
        if self.connection:
            self.connection.emit_signal(
                None, OBJECT_PATH, "org.kosherlinux.Daemon1.Profiles", "PolicyChanged",
                GLib.Variant("(i)", (self.policy.revision,)))
        return None

    def impl_AutoAppUpdateStatus(self):
        from . import appupdates, updates

        state = appupdates.load_state()
        schedule = self.policy.app_update_schedule
        return GLib.Variant("(s)", (json.dumps({
            "schedule": schedule, "mode": self.policy.app_update_mode,
            "running": self._auto_apps_lock.locked(),
            "last_success": state.get("last_success"),
            "last_attempt": state.get("last_attempt"),
            "last_error": state.get("last_error"),
            "next_due": updates.next_due(schedule, state.get("last_success")),
        }),))

    def impl_PendingAppUpdates(self, *, _uid: int):
        from . import appupdates

        enabled = (self.policy.app_update_schedule != "off"
                   and self.policy.app_update_mode == "notify")
        pending = appupdates.notice(appupdates.load_state(), _uid) if enabled else {}
        return GLib.Variant("(s)", (json.dumps(pending),))

    def impl_RunAutoAppUpdate(self, now: bool = False):
        """Start one due app run, independently of bootc or its schedule."""
        import time
        from . import appupdates, updates

        if not self._auto_apps_lock.acquire(blocking=False):
            return GLib.Variant("(s)", (json.dumps(
                {"result": "skipped", "reason": "app updates are already running"}),))
        try:
            state = appupdates.load_state()
            on_battery, battery = self._power()
            settings = (self.policy.app_update_schedule, self.policy.app_update_mode)
            stamp = time.time()
            skip = updates.skip_reason(settings[0], state, stamp, force=bool(now),
                                       metered=updates.is_metered(self._metered()),
                                       on_battery=on_battery, battery=battery,
                                       busy=bool(self.app_manager.pending))
            if skip:
                self._auto_apps_lock.release()
                return GLib.Variant("(s)", (json.dumps({"result": "skipped", "reason": skip}),))
            # Snapshot the account list; the worker rechecks current authority
            # before each operation. No worker mutates the policy.
            uids = sorted({u.uid for u in self.policy.users if u.uid > 0})
            thread = threading.Thread(target=self._auto_app_updates,
                                      args=(state, stamp, settings, uids),
                                      name="auto-app-updates", daemon=True)
            thread.start()
        except Exception:
            self._auto_apps_lock.release()
            raise
        return GLib.Variant("(s)", (json.dumps({"result": "started"}),))

    def _auto_app_updates(self, state: dict, stamp: float, settings: tuple, uids: list) -> None:
        from . import appupdates, updates

        errors = []
        state["last_attempt"] = stamp

        def enabled() -> bool:
            return settings == (self.policy.app_update_schedule, self.policy.app_update_mode)

        def run(entries: list, uid=None) -> list:
            remaining = []
            for entry in entries:
                if settings[1] == "notify":
                    remaining.append(entry)
                    continue
                on_battery, battery = self._power()
                if (not enabled() or (uid is not None and self.policy.user(uid) is None)
                        or updates.is_metered(self._metered())
                        or updates.battery_too_low(on_battery, battery)):
                    raise PolicyError("app updates paused after settings, network or battery changed")
                try:
                    kw = {} if uid is None else {"uid": uid, "as_root": not self._developer(uid)}
                    self.app_manager.update(entry["ref"], **kw).result(timeout=7200)
                    if uid is not None:
                        self._forget_nix_update(uid, entry["ref"])
                except Exception as e:
                    errors.append(f"{entry['ref']}: {e}")
                    remaining.append(entry)
            return remaining

        try:
            appupdates.save_state(state)
            try:
                state["flatpak"] = run(apps.refresh_updates(strict=True))
            except Exception as e:
                errors.append(f"Flatpak: {e}")
            accounts = state.setdefault("accounts", {})
            for uid in uids:
                if not enabled():
                    raise PolicyError("app update settings changed; remaining work stopped")
                if self.policy.user(uid) is None:
                    accounts.pop(str(uid), None)
                    continue
                try:
                    accounts[str(uid)] = run(self._check_nix_updates(uid), uid)
                except Exception as e:
                    errors.append(f"Account {uid}: {e}")
            if not enabled():
                raise PolicyError("app update settings changed; remaining work stopped")
            if errors:
                state["last_error"] = "; ".join(errors)
            else:
                state["last_success"] = stamp
                state.pop("last_error", None)
            appupdates.save_state(state)
        except Exception as e:
            state["last_error"] = str(e)
            try:
                appupdates.save_state(state)
            except OSError:
                log.exception("could not save automatic app update status")
        finally:
            if state.get("last_error"):
                log.warning("automatic app updates: %s", state["last_error"])
            self._auto_apps_lock.release()

    def impl_PendingUpdate(self):
        """The update waiting for a restart, for the mark in every
        person's panel: {"version", "digest", "announce"} or {}. Any
        account may ask; it is answered from kosherd's own note, so nobody
        runs bootc for it."""
        from . import updates

        state = updates.load_state()
        pending = updates.pending_update(state, updates.boot_id())
        # The note can outlive the update when something other than kosherd
        # discarded it; ostree's own marker for a staged deployment says,
        # without running anything.
        if pending and not updates.staged_on_disk():
            updates.clear_staged(state)
            updates.save_state(state)
            self._emit_system_signal("UpdateReady", "(ssb)", ("", "", False))
            pending = None
        return GLib.Variant("(s)", (json.dumps(pending or {}),))

    def impl_RunAutoUpdate(self, now: bool = False):
        """One automatic run, what the timer starts: check when due, and
        when there is a newer version, start downloading it and return.
        `now` skips only "not due yet". Never restarts the computer."""
        import time as _time

        return GLib.Variant("(s)", (json.dumps(self._auto_update(_time.time(), bool(now))),))

    def _auto_update(self, now: float, force: bool = False) -> dict:
        from . import updates

        state = updates.load_state()
        on_battery, battery = self._power()
        skip = updates.skip_reason(self.policy.auto_updates, state, now, force=force,
                                   metered=updates.is_metered(self._metered()),
                                   on_battery=on_battery, battery=battery,
                                   busy=self._updating())
        if skip:
            log.info("automatic update: skipped, %s", skip)
            return {"result": "skipped", "reason": skip}
        state["last_attempt"] = now
        try:
            deployment = self._deployment()
            if deployment.get("error"):
                raise PolicyError(deployment["error"])
            if deployment.get("kept"):
                log.info("automatic update: skipped, a test build is being tried")
                return {"result": "skipped", "reason": "a test build is being tried"}
            res = self._bootc("upgrade", "--check")
        except PolicyError as e:
            return self._auto_failed(state, str(e))
        image = ((deployment.get("staged") or {}).get("image")
                 or (deployment.get("booted") or {}).get("image"))
        # The same judgement as the Check button's (#207): a check that
        # could not reach the registry is "couldn't check", never up to date.
        info = updates.judge_check(res.returncode, res.stdout, res.stderr, deployment,
                                   updates.inspect_registry(image))
        if not info.get("ok"):
            return self._auto_failed(state, info.get("error") or "the update check failed")
        action = updates.after_check(info)
        if action != "download":
            state["last_success"] = now
            state.pop("last_error", None)
            updates.save_state(state)
            if action == "staged":
                self._sync_pending(announce=True)
            log.info("automatic update: %s", {
                "none": "up to date", "staged": "already downloaded",
                "left": "the newest is the version this computer went back from"}[action])
            return {"result": action, "version": info.get("version")}

        booted = deployment.get("booted") or {}
        argv = updates.upgrade_argv(booted.get("image"), bool(booted.get("verified")))
        try:
            before = updates.deployments(self._bootc_status())
        except PolicyError as e:
            return self._auto_failed(state, str(e))
        updates.save_state(state)
        log.info("automatic update: downloading %s (%s)", info.get("version") or "a new version",
                 " ".join(argv))

        def finished(ok: bool, error: str) -> None:
            self._auto_finished(ok, error, before, now)

        self._update_thread = updates.run_upgrade(self._on_update_progress, finished,
                                                  argv=argv)
        return {"result": "downloading", "version": info.get("version")}

    def _auto_failed(self, state: dict, error: str) -> dict:
        """A check or download that did not work: logged, kept for the
        admin app, and tried again at the next run. The time of the last
        check that worked stays as it was, which is what makes it due."""
        from . import updates

        log.warning("automatic update failed, trying again at the next run: %s", error)
        state["last_error"] = error
        try:
            updates.save_state(state)
        except OSError:
            log.exception("could not note the failed update")
        return {"result": "failed", "error": error}

    def _auto_finished(self, ok: bool, error: str, before: list, started: float) -> None:
        """The automatic download ended: on success, tell people once; on
        failure, take away anything it staged and note the error."""
        from . import updates

        self._emit_system_signal("UpdateFinished", "(bs)", (bool(ok), str(error)))
        state = updates.load_state()
        if not ok:
            try:
                key = updates.staged_to_discard(before, updates.deployments(self._bootc_status()))
                if key:
                    log.warning("automatic update: removing what the failed download staged")
                    self._undeploy([key])
            except PolicyError:
                log.exception("could not check what the failed download left")
            self._auto_failed(state, error or "the download did not finish")
            return
        state["last_success"] = started
        state.pop("last_error", None)
        updates.save_state(state)
        self._sync_pending(announce=True)

    def _sync_pending(self, announce: bool = False, always: bool = False) -> None:
        """Note what waits for the next restart, from bootc's status, and
        tell the sessions: UpdateReady(version, digest, announce) with an
        empty digest when nothing waits any more. `announce` asks for the
        pop-up; it is given once per version, and only with notices on."""
        from . import updates

        try:
            deployment = self._deployment()
            if deployment.get("error"):
                return
            staged = deployment.get("staged") or {}
            state = updates.load_state()
            if staged:
                digest = staged.get("digest") or staged.get("version") or staged.get("image") or "staged"
                pop = updates.record_staged(state, staged.get("version"), digest,
                                            updates.boot_id(),
                                            announce=announce and (always or self.policy.update_notify))
                updates.save_state(state)
                self._emit_system_signal("UpdateReady", "(ssb)",
                                         (staged.get("version") or "", digest, pop))
            elif updates.clear_staged(state):
                updates.save_state(state)
                self._emit_system_signal("UpdateReady", "(ssb)", ("", "", False))
        except Exception:  # noqa: BLE001 - the panel mark is not worth failing an update over
            log.exception("could not note the update waiting for a restart")

    def _metered(self):
        """NetworkManager's Metered value, or None when it cannot say."""
        return self._system_property("org.freedesktop.NetworkManager",
                                     "/org/freedesktop/NetworkManager",
                                     "org.freedesktop.NetworkManager", "Metered")

    def _power(self) -> tuple[bool, float | None]:
        """(on battery, percent) from UPower; (False, None) without it."""
        on_battery = self._system_property("org.freedesktop.UPower", "/org/freedesktop/UPower",
                                           "org.freedesktop.UPower", "OnBattery")
        if not on_battery:
            return False, None
        percent = self._system_property("org.freedesktop.UPower",
                                        "/org/freedesktop/UPower/devices/DisplayDevice",
                                        "org.freedesktop.UPower.Device", "Percentage")
        return True, percent

    def _system_property(self, name: str, path: str, iface: str, prop: str):
        if getattr(self, "connection", None) is None:
            return None
        try:
            result = self.connection.call_sync(
                name, path, "org.freedesktop.DBus.Properties", "Get",
                GLib.Variant("(ss)", (iface, prop)), GLib.VariantType("(v)"),
                Gio.DBusCallFlags.NONE, 5000, None)
            return result.unpack()[0]
        except GLib.Error:
            return None

    def impl_Reboot(self):
        """Restart the computer, for the Restart button after an update.

        Done here rather than by the session: logind lets an active session
        reboot on its own only while it is the only one, and a family
        computer often has two people signed in — the stock rule for that
        case wants a polkit admin, of which this system has none.
        """
        res = subprocess.run(["systemctl", "reboot"], capture_output=True, text=True)
        if res.returncode != 0:
            raise PolicyError(f"could not restart: {res.stderr.strip()}")
        return None

    def impl_SystemHealth(self):
        """The failed system services, how they stopped and what they last
        logged, for an administrator, who cannot read the journal (#337)."""
        from . import health

        return GLib.Variant("(s)", (json.dumps(health.report()),))

    def impl_DeploymentStatus(self):
        """Which image is booted, and which one "go back" would return to."""
        return GLib.Variant("(s)", (json.dumps(self._deployment()),))

    def _deployment(self) -> dict:
        """`bootc status` as the plain dict both DeploymentStatus and the
        channel calls want.

        Read defensively: bootc's JSON has moved between releases and this
        must degrade to "unknown" rather than raise, because the one moment
        somebody needs this screen is when the machine is already unwell.
        """
        status: dict = {"booted": None, "rollback": None,
                        "rollback_queued": False, "staged": None, "kept": None}
        try:
            doc = self._bootc_status()
        except PolicyError as e:
            status["error"] = str(e)
            return status

        def describe(entry) -> dict | None:
            if not isinstance(entry, dict):
                return None
            from . import updates

            image = entry.get("image")
            image = image.get("image") if isinstance(image, dict) else None
            ref = image.get("image") if isinstance(image, dict) else None
            outer = entry.get("image")
            label = outer.get("version") if isinstance(outer, dict) else None
            stamp = outer.get("timestamp") if isinstance(outer, dict) else None
            # The deployment's own VERSION file first; the image label only
            # when the tree cannot be read (it was Fedora's date on older
            # builds, and ours from 0.1.0-pre.058 on).
            version = _deployment_version(entry) or label
            # bootc verifies the image policy only for a deployment whose
            # reference says so; "containerPolicy" is that (updates.py).
            verified = isinstance(image, dict) and image.get("signature") == "containerPolicy"
            digest = outer.get("imageDigest") if isinstance(outer, dict) else None
            return {"image": ref, "version": version, "timestamp": stamp,
                    "channel": updates._channel(ref) if ref else None,
                    "verified": verified, "digest": digest,
                    "pinned": bool(entry.get("pinned"))}

        status["booted"] = describe(doc.get("booted"))
        status["rollback"] = describe(doc.get("rollback"))
        status["staged"] = describe(doc.get("staged"))
        status["rollback_queued"] = bool(doc.get("rollbackQueued", False))
        # The deployment kept while a build is tried (TryImage): pinned, so
        # ostree never drops it, wherever bootc lists it.
        others = doc.get("otherDeployments") if isinstance(doc.get("otherDeployments"), list) else []
        status["kept"] = next((describe(e) for e in [doc.get("booted"), doc.get("rollback"), *others]
                               if isinstance(e, dict) and e.get("pinned")), None)
        return status

    def _bootc_status(self) -> dict:
        """`bootc status --json`'s `status` document, or a PolicyError that
        says in words why there is none."""
        res = self._bootc("status", "--json")
        if res.returncode != 0:
            raise PolicyError((res.stderr or res.stdout).strip())
        try:
            doc = json.loads(res.stdout)["status"]
        except (ValueError, KeyError, TypeError) as e:
            raise PolicyError(f"could not read bootc status: {e}") from e
        if not isinstance(doc, dict):
            raise PolicyError("could not read bootc status: no status object")
        return doc

    # ---- trying a build (#90) ---------------------------------------------

    def _ostree_admin(self, *args: str) -> None:
        """One `ostree admin` command (pin, undeploy); its failure is the
        caller's error, in ostree's words."""
        argv = ["ostree", "admin", *args]
        try:
            res = subprocess.run(argv, capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.SubprocessError) as e:
            raise PolicyError(f"{' '.join(argv)} failed: {e}") from e
        if res.returncode != 0:
            raise PolicyError(f"{' '.join(argv)} failed: {(res.stderr or res.stdout).strip()}")

    def _ostree_index_of(self) -> dict[str, int]:
        """Each deployment's index as `ostree admin pin` and `undeploy`
        count them, by the `checksum.serial` key bootc's status also
        carries."""
        from . import updates

        try:
            res = subprocess.run(["ostree", "admin", "status"], capture_output=True,
                                 text=True, timeout=60)
        except (OSError, subprocess.SubprocessError) as e:
            raise PolicyError(f"ostree admin status failed: {e}") from e
        if res.returncode != 0:
            raise PolicyError(f"ostree admin status failed: {(res.stderr or res.stdout).strip()}")
        return {d["key"]: d["index"] for d in updates.parse_ostree_status(res.stdout)}

    def _undeploy(self, keys: list[str]) -> None:
        """Remove deployments by key, highest index first, since each
        removal renumbers the ones after it."""
        if not keys:
            return
        index_of = self._ostree_index_of()
        indices = sorted((index_of[k] for k in keys if k in index_of), reverse=True)
        for index in indices:
            self._ostree_admin("undeploy", str(index))

    def impl_TryImage(self, what: str, _guardian_pw: str = ""):
        """Run a build that is not on any channel — a pull request's, a
        version's — while keeping the deployment this machine came from.

        The first try pins the booted deployment, so ostree keeps it
        however many builds follow; every try removes the test builds no
        longer booted; then the same pull and staged restart as an update,
        on the same signals (see updates.trial_plan). Guardian-gated like a
        channel switch: it puts the computer on a build nobody has tested.
        """
        from . import updates

        self._refuse_if_updating()
        deps = updates.deployments(self._bootc_status())
        booted = next((d for d in deps if d["place"] == "booted"), {})
        try:
            target = updates.trial_target(booted.get("image") or "", what)
            plan = updates.trial_plan(deps, target)
        except ValueError as e:
            raise PolicyError(str(e)) from e
        if plan["pin"]:
            index = self._ostree_index_of().get(plan["pin"])
            if index is None:
                raise PolicyError("ostree does not list the booted deployment, "
                                  "so it cannot be kept")
            self._ostree_admin("pin", str(index))
            log.info("kept the booted deployment (%s) while builds are tried",
                     booted.get("image"))
        self._undeploy(plan["undeploy"])
        log.info("trying %s: %s", target, " ".join(plan["argv"]))
        self._trying = True
        self._update_thread = updates.run_upgrade(
            self._on_update_progress, self._on_update_finished, argv=plan["argv"])
        return None

    def impl_ReturnToKept(self):
        """Back to the deployment kept by TryImage, with no download: the
        test builds in between are removed so the kept one is next in
        line, `bootc rollback` queues it (and discards a staged build),
        and the pin comes off. Not guardian-gated: the kept image is the
        one this machine ran before the guardian let a test build on, so
        this only undoes a change the guardian already agreed to."""
        from . import updates

        try:
            plan = updates.return_plan(updates.deployments(self._bootc_status()))
        except ValueError as e:
            raise PolicyError(str(e)) from e
        self._undeploy(plan["undeploy"])
        if plan["rollback"]:
            after = updates.deployments(self._bootc_status())
            rollback = next((d for d in after if d["place"] == "rollback"), None)
            if rollback is None or rollback.get("key") != plan["kept"].get("key"):
                raise PolicyError("the kept version is not the one a restart would "
                                  "go back to; 'kosherctl system status' shows what is "
                                  "on the disk")
            res = self._bootc("rollback")
            if res.returncode != 0:
                raise PolicyError(f"bootc rollback failed: {res.stderr.strip()}")
        index = self._ostree_index_of().get(plan["unpin"])
        if index is not None:
            self._ostree_admin("pin", "--unpin", str(index))
        log.info("back to the kept deployment %s", plan["kept"].get("image"))
        self._sync_pending()
        return None

    def impl_Rollback(self, _guardian_pw: str = ""):
        """Go back to the deployment this machine booted before.

        Guardian-gated like the calls that weaken the filter (the
        dispatcher checks the password before this runs). The image gone
        back to carries the filter it was built with, which can be older
        and weaker than the one running now, so an administrator alone
        must not be able to choose it (F11 on #33).

        The automatic return does not come through here. When a new image
        fails to bring the filter up, greenboot's boot counter takes the
        machine back to the last good deployment with nobody present and
        no password, so a family is never left with a broken computer
        waiting on the guardian.
        """
        res = self._bootc("rollback")
        if res.returncode != 0:
            raise PolicyError(f"bootc rollback failed: {res.stderr.strip()}")
        # A rollback discards a staged update; the mark in the panel goes.
        self._sync_pending()
        # The dispatcher writes the activity entry, because Rollback is in
        # access.CHANGES — "who put this machine back?" deserves an answer
        # in the same log as every other change.
        return None

    # ---- Network ---------------------------------------------------------

    # -- Wi-Fi that wants a sign-in (wifiportal.py) --

    def impl_WifiSignIn(self):
        """The sign-in page that is open, and a fresh look at the network:
        a session that just started asks this, and nothing is looked at
        while nobody is signed in."""
        self._wifi_wanted.set()
        return GLib.Variant("(s)", (self.wifi_sign_in.url,))

    def _network_changed(self, _conn, _sender, _path, _iface, _signal, params, _data) -> None:
        changed = params.unpack()[1]
        if "PrimaryConnection" in changed or "Connectivity" in changed:
            self._wifi_wanted.set()

    def _write_wifi_sign_in(self, hosts, servers, ports) -> None:
        from .apply import _write_atomic
        wifiportal.put_in_force(hosts, servers, ports, write_file=_write_atomic)

    def _emit_wifi_sign_in(self, url: str) -> None:
        if self.connection is not None:
            self.connection.emit_signal(
                None, OBJECT_PATH, "org.kosherlinux.Daemon1.Network", "WifiSignInChanged",
                GLib.Variant("(s)", (url,)))

    def _network_now(self) -> tuple[str, list[str]]:
        """(the network this computer is on, the resolvers it named)."""
        active = self._system_property(NM_NAME, NM_PATH, NM_NAME, "PrimaryConnection")
        if not active or active == "/":
            return "", []
        ip4 = self._system_property(NM_NAME, active, NM_NAME + ".Connection.Active", "Ip4Config")
        found = self._system_property(NM_NAME, ip4, NM_NAME + ".IP4Config", "NameserverData") \
            if ip4 and ip4 != "/" else None
        return str(active), [str(n.get("address", "")) for n in found or ()]

    def _watch_wifi_sign_in(self) -> None:
        """One thread for the life of kosherd: looks when the network
        changes, a few times more for a network that is still coming up,
        and every few seconds while a sign-in page is open."""
        # Whatever a kosherd that was stopped mid-way left in force.
        try:
            self._write_wifi_sign_in([], [], [])
        except Exception:  # noqa: BLE001 - the resolvers may not be up yet
            log.exception("wifi sign-in: could not clear the last one")
        again: list[float] = []
        while True:
            signalled = self._wifi_wanted.wait(again.pop(0) if again else None)
            self._wifi_wanted.clear()
            try:
                if not self.wifi_sign_in.open and not self._logind_sessions():
                    again = []
                    continue
                if self.wifi_sign_in.check(*self._network_now()):
                    again = [wifiportal.POLL_SECONDS]
                elif signalled and self.wifi_sign_in.state == "offline":
                    again = [3, 10, 30]
                elif self.wifi_sign_in.state != "offline":
                    again = []
            except Exception:  # noqa: BLE001 - the next change is looked at again
                log.exception("wifi sign-in: the check failed")
                again = [30] if self.wifi_sign_in.open else []

    def impl_SetCaptiveMode(self, uid: int, minutes: int):
        self._managed(uid)
        if not 1 <= minutes <= nft.MAX_CAPTIVE_MINUTES:
            raise PolicyError(f"captive window must be 1-{nft.MAX_CAPTIVE_MINUTES} minutes")
        res = subprocess.run(
            ["nft", "-f", "-"],
            input="".join(f"add element inet kosher {name} {{ {uid} timeout {minutes}m }}\n"
                          for name in ("captive", "captive_marks")),
            capture_output=True, text=True,
        )
        if res.returncode != 0:
            raise PolicyError(f"could not open captive window: {res.stderr.strip()}")
        return None

    # ---- First-boot setup ------------------------------------------------

    # ---- Tailscale (tailnet.py) ------------------------------------------

    def _tailnet_allowed_changed(self) -> None:
        """Tailscale's sites and the tailnet's names were allowed or taken
        away (#211): apply the policy again, on the main loop like every
        other apply. The nft reload empties the address sets, so a name
        allowed a moment ago stops opening anything at once. From a
        worker thread this waits, so a sign-in returns its address only
        once a filtered account can open it."""
        done = threading.Event()

        def work():
            try:
                apply_policy(self.policy)
            except Exception:  # noqa: BLE001 - the last good rules stay loaded
                log.exception("could not apply the Tailscale names")
            finally:
                done.set()
            return False

        GLib.idle_add(work)
        if threading.current_thread() is not threading.main_thread():
            done.wait(120)

    def impl_TailscaleStatus(self):
        """Who this computer is signed in to Tailscale as, and whether it is
        connected. Reading it also brings the resolvers' tailnet forward in
        line, so a sign-in finished in the browser takes effect at the
        admin app's next look even if the daemon missed the moment."""
        from . import tailnet

        if not self.policy.tailscale:
            # tailscaled is not running; asking it would only say so.
            return GLib.Variant("(s)", (json.dumps({
                "enabled": False, "installed": tailnet.installed(), "state": "Off",
                "signed_in": False, "connected": False}),))
        try:
            now = tailnet.refresh_dns() or tailnet.status()
        except tailnet.TailnetError as e:
            raise PolicyError(str(e)) from None
        return GLib.Variant("(s)", (json.dumps({**now, "enabled": True}),))

    def impl_TailscaleSignIn(self, _guardian_pw: str):
        """Start signing in; return the address the administrator opens.

        Guardian-gated: joining a tailnet puts the family's computer on a
        network with other people's machines, and every account can then
        reach them by name (through its own filter). The address is for a
        browser on any device; the sign-in finishes there.
        """
        from . import tailnet

        def finished(ok: bool) -> None:
            # Either way: a sign-in that gave up takes Tailscale's sites
            # away again (#211).
            tailnet.refresh_dns()

        if not self.policy.tailscale:
            raise PolicyError("Tailscale is switched off on this computer; turn it on "
                              "under Advanced first")
        try:
            url = tailnet.sign_in(on_finished=finished)
        except tailnet.TailnetError as e:
            tailnet.refresh_dns()
            raise PolicyError(str(e)) from None
        # The sign-in page must open for whoever is at the computer.
        tailnet.refresh_dns()
        return GLib.Variant("(s)", (url,))

    def impl_TailscaleSignOut(self):
        """Not guardian-gated: leaving the tailnet takes a way out of the
        house away and opens nothing, like a rollback onto an image this
        machine already ran."""
        from . import tailnet

        try:
            tailnet.sign_out()
        except tailnet.TailnetError as e:
            raise PolicyError(str(e)) from None
        finally:
            tailnet.forget()
        return None

    def impl_SetTailscaleEnabled(self, enabled: bool, _guardian_pw: str):
        """Run tailscaled, or stop it (#220). The service changes first and
        the policy is saved after; a save that fails puts the service back.

        Off keeps the sign-in: the computer drops off the tailnet and its
        names stop resolving, and switching it on again reconnects without
        a new sign-in. Signing out is its own button."""
        from . import tailnet

        on = bool(enabled)
        before = bool(self.policy.tailscale)
        if on and not tailnet.installed():
            raise PolicyError("Tailscale is not installed on this computer")
        try:
            tailnet.set_running(on)
        except tailnet.TailnetError as e:
            raise PolicyError(str(e)) from None
        self.policy.tailscale = on
        try:
            policy_mod.save(self.policy)
        except Exception:
            try:
                tailnet.set_running(before)
            except tailnet.TailnetError:
                log.exception("could not put Tailscale back")
            raise
        if on:
            tailnet.refresh_dns_later(delay=3)
        else:
            tailnet.forget()
        if self.connection:
            self.connection.emit_signal(
                None, OBJECT_PATH, "org.kosherlinux.Daemon1.Profiles", "PolicyChanged",
                GLib.Variant("(i)", (self.policy.revision,)))
        log.info("tailscale: switched %s", "on" if on else "off")
        return None

    def impl_SetKeydEnabled(self, enabled: bool, _guardian_pw: str):
        """Key remapping for the whole computer (#230). keyd.service changes
        first and the policy is saved after; a save that fails puts the
        service back.

        Off stops keyd and forgets every person's set, so nobody's keys
        are remapped; their files stay in their homes. On starts it, and
        each session's kosher-keyboard sends its files again when it sees
        PolicyChanged, so the person at the screen has their keys at once."""
        on = bool(enabled)
        before = bool(self.policy.keyd)
        try:
            keyboard.set_running(on)
        except keyboard.KeymapError as e:
            raise PolicyError(str(e)) from None
        self.policy.keyd = on
        try:
            policy_mod.save(self.policy)
        except Exception:
            self.policy.keyd = before
            try:
                keyboard.set_running(before)
            except keyboard.KeymapError:
                log.exception("could not put keyd back")
            raise
        self.keyboards.set_enabled(on)
        if self.connection:
            self.connection.emit_signal(
                None, OBJECT_PATH, "org.kosherlinux.Daemon1.Profiles", "PolicyChanged",
                GLib.Variant("(i)", (self.policy.revision,)))
        log.info("keyd: switched %s", "on" if on else "off")
        return None

    @staticmethod
    def _account_homes() -> list[str]:
        """The people's home folders: every account in the range useradd
        gives people, managed or not."""
        import pwd

        return [p.pw_dir for p in pwd.getpwall() if 1000 <= p.pw_uid < 60000]

    def _settle_advanced(self) -> None:
        """At start: decide the Advanced switches for a computer that had
        Tailscale, Syncthing or keyd before there were switches (#220,
        #230) — each stays on if it was in use — then put tailscaled and
        keyd in step."""
        from . import tailnet

        settled = False
        if self.policy.tailscale is None:
            self.policy.tailscale = tailnet.signed_in_before()
            settled = True
        if self.policy.syncthing is None:
            self.policy.syncthing = bool(syncthing.load_registry()) or any(
                syncthing.REF in u.approved_apps for u in self.policy.users)
            settled = True
        if self.policy.keyd is None:
            self.policy.keyd = keyboard.used_before(self._account_homes())
            settled = True
        if settled:
            log.info("advanced: tailscale %s, syncthing %s, keyd %s",
                     "on" if self.policy.tailscale else "off",
                     "on" if self.policy.syncthing else "off",
                     "on" if self.policy.keyd else "off")
            try:
                policy_mod.save(self.policy)
            except Exception:  # noqa: BLE001 - decided again at the next start
                log.exception("could not save the Advanced switches")
        if tailnet.installed():
            try:
                tailnet.set_running(self.policy.tailscale, wait=False)
            except tailnet.TailnetError:
                log.exception("could not put tailscaled in step with the policy")
        self.keyboards.set_enabled(bool(self.policy.keyd))
        try:
            keyboard.set_running(bool(self.policy.keyd), wait=False)
        except keyboard.KeymapError:
            log.exception("could not put keyd in step with the policy")

    def setup_complete(self) -> bool:
        """Setup is finished only when FinishSetup has stamped it.

        Deliberately NOT "an admin exists": the wizard creates the admin and
        then still has to set the guardian and boot passwords, and a wizard
        interrupted midway must be able to resume. CreateFirstAdmin carries
        its own guard against a second admin.
        """
        return SETUP_STAMP.exists()

    def impl_IsComplete(self):
        return GLib.Variant("(b)", (self.setup_complete(),))

    def impl_AdminExists(self):
        """Whether the account step is already done, and who it made.

        This is what lets the wizard RESUME. A finish step that failed (the
        boot password could not be written, say) left the admin created but
        setup unstamped; the wizard came back up at the account page and
        insisted on a second account, because it had no way to ask.
        """
        admin = next((u for u in self.policy.users if u.admin), None)
        return GLib.Variant("(bs)", (admin is not None,
                                     admin.username if admin else ""))

    @staticmethod
    def _human_accounts() -> list[str]:
        """Login accounts that exist before setup made any: uid 1000+, a
        real shell, and not one of ours. An installer, a kickstart or a
        dev image may have created one."""
        import pwd

        return sorted(
            e.pw_name for e in pwd.getpwall()
            if 1000 <= e.pw_uid < 60000
            and not e.pw_name.startswith("kosher-")
            and e.pw_shell not in ("/sbin/nologin", "/usr/sbin/nologin", "/bin/false"))

    def impl_ExistingAccounts(self):
        return GLib.Variant("(as)", (self._human_accounts(),))

    def impl_CreateFirstAdmin(self, username: str, full_name: str, password: str):
        if any(u.admin for u in self.policy.users):
            raise PolicyError("an administrator account already exists")
        uid = self._make_admin(username, full_name, password)
        log.info("first admin created: %s (uid %d)", username, uid)
        return GLib.Variant("(i)", (uid,))

    def _make_admin(self, username: str, full_name: str, password: str) -> int:
        """Setup only: an administrator with the password typed in the
        wizard, on a new account or one the computer already had."""
        import pwd

        if len(password) < 6:
            raise PolicyError("password must be at least 6 characters")
        if "\n" in password or "\r" in password:
            raise PolicyError("a password cannot contain a line break")
        try:
            existing = pwd.getpwnam(username)
        except KeyError:
            existing = None

        if existing is None:
            uid = self._accounts_create_user(username, full_name)
        elif username in self._human_accounts():
            # Adopt it. Refusing here ("already exists") was a dead end: the
            # person had to invent a second account for a computer that
            # already had the one they wanted. The password they type
            # becomes its password; whatever the installer set is gone.
            uid = existing.pw_uid
            log.info("adopting existing account %s (uid %d) as an administrator",
                     username, uid)
        else:
            raise PolicyError(f"'{username}' is a system account; choose another name")
        try:
            # A real password here (not SET_AT_LOGIN): it is needed
            # immediately, for polkit prompts or a guardian's approval.
            res = subprocess.run(["chpasswd"], input=f"{username}:{password}",
                                 capture_output=True, text=True)
            if res.returncode != 0:
                raise PolicyError(f"could not set password: {res.stderr.strip()}")
            subprocess.run(["usermod", "-aG", "kosher-admin", username], check=False)

            # Through _new_user, so the administrator gets the same default
            # category floor as any account. Built directly, this account had
            # NO categories: the first real family test found gambling, dating
            # and VPN sites all open for the admin — "filtered" that filtered
            # nothing, on the one account every machine has.
            admin = self._new_user(uid, username, "filtered", admin=True)
            admin.admin = True
            self.policy.users.append(admin)
            self._save_and_apply()
        except Exception:
            # Nothing half made: an account this call created goes again, so
            # the same name works the next time the button is pressed.
            if existing is None:
                try:
                    self._accounts_delete_user(uid)
                except Exception:  # noqa: BLE001 - report the original failure
                    log.exception("could not remove the half-created account %s", username)
            raise
        return uid

    def impl_NetworkStatus(self):
        from . import wifi

        return GLib.Variant("(s)", (json.dumps(wifi.status()),))

    def impl_ListWifi(self):
        from . import wifi

        try:
            return GLib.Variant("(s)", (json.dumps(wifi.networks()),))
        except wifi.WifiError as e:
            raise PolicyError(str(e))

    def impl_ConnectWifi(self, ssid: str, password: str):
        from . import wifi

        try:
            wifi.connect(ssid, password)
        except wifi.WifiError as e:
            raise PolicyError(str(e))
        return None

    def impl_DiskSecurity(self):
        from . import disksecurity

        try:
            from . import tpmunlock
            info = disksecurity.inspect()
            info["tpm"] = tpmunlock.status(info)
            return GLib.Variant("(s)", (json.dumps(info),))
        except disksecurity.DiskError as exc:
            raise PolicyError(str(exc)) from None

    def impl_SetupDiskTpm(self, disk_password: str, enabled: bool):
        from . import disksecurity, tpmunlock

        try:
            tpmunlock.schedule(disk_password, enabled)
        except disksecurity.DiskError as exc:
            raise PolicyError(str(exc)) from None

    def impl_DiskUnlockStatus(self):
        from . import disksecurity, tpmunlock

        try:
            return GLib.Variant("(s)", (json.dumps(tpmunlock.status()),))
        except disksecurity.DiskError as exc:
            raise PolicyError(str(exc)) from None

    def impl_EnrollDiskTpm(self, disk_password: str):
        from . import disksecurity, tpmunlock

        try:
            tpmunlock.enroll(disk_password)
        except disksecurity.DiskError as exc:
            raise PolicyError(str(exc)) from None

    def impl_PrepareDiskRecovery(self, disk_password: str):
        from . import disksecurity

        try:
            disksecurity.grow_root(passphrase=disk_password)
            return GLib.Variant("(s)", (disksecurity.prepare(disk_password),))
        except disksecurity.DiskError as exc:
            raise PolicyError(str(exc)) from None

    def impl_ConfirmDiskRecovery(self, recovery_key: str):
        from . import disksecurity

        try:
            disksecurity.confirm(recovery_key)
        except disksecurity.DiskError as exc:
            raise PolicyError(str(exc)) from None
        return None

    def impl_FinishSetup(self, guardian_password: str, grub_password: str):
        def guardian() -> None:
            if guardian_password:
                self.guardian.set_password(guardian_password, replace=True)
                self.policy.guardian_enabled = True
                self._save_and_apply()

        self._finish_setup(guardian, grub_password)
        return None

    def impl_FinishSetupWithGuardianAccount(self, username: str, full_name: str,
                                            password: str, two_way: bool,
                                            grub_password: str):
        """Finish setup with a second administrator as the guardian (#80).
        The password typed for the guardian is their login password."""
        first = next((u for u in self.policy.users if u.admin), None)

        def guardian() -> None:
            if username == first.username:
                raise PolicyError(f"{username} is the administrator already; the guardian "
                                  "needs an account of their own")
            uid = self._make_admin(username, full_name, password)
            self._set_guards(first.uid, uid, two_way)
            log.info("guardian account created: %s (uid %d)", username, uid)

        self._finish_setup(guardian, grub_password)
        return None

    def _finish_setup(self, guardian, grub_password: str) -> None:
        """The guardian goes last, after everything that can fail: a step
        that failed after it left a guardian behind that the person, back on
        the wizard's page, had no way to change."""
        if not any(u.admin for u in self.policy.users):
            raise PolicyError("create the administrator account first")
        from . import disksecurity

        try:
            disksecurity.require_ready()
        except disksecurity.DiskError as exc:
            raise PolicyError(str(exc)) from None
        if grub_password:
            self._set_grub_password(grub_password)
        guardian()
        SETUP_STAMP.parent.mkdir(parents=True, exist_ok=True)
        SETUP_STAMP.write_text("1\n")
        subprocess.run(["systemctl", "disable", "kosher-firstboot.service"],
                       capture_output=True)
        log.info("initial setup complete")

    @staticmethod
    def _set_grub_password(password: str) -> None:
        """Password-protect the boot menu (blocks kernel-argument edits).

        Checked against the GRUB source, because getting this wrong locks a
        family out of their own computer: with `superusers` set, GRUB
        restricts an entry to superusers only when the entry has a users
        list. Fedora's blscfg passes users=NULL for a BLS entry with no
        `grub_users` field, and ostree's entries have none — so they still
        BOOT freely; only editing an entry or opening the command line asks
        for this password. Which is exactly the point.
        """
        res = subprocess.run(["grub2-mkpasswd-pbkdf2"], text=True,
                             input=f"{password}\n{password}\n", capture_output=True)
        if res.returncode != 0:
            raise PolicyError(f"could not hash the boot password: {res.stderr.strip()}")
        digest = next((line.split()[-1] for line in res.stdout.splitlines()
                       if "grub.pbkdf2" in line), None)
        if digest is None:
            raise PolicyError("unexpected grub2-mkpasswd-pbkdf2 output")
        try:
            write_grub_user_cfg(password_digest=digest)
        except OSError as e:
            raise PolicyError(
                f"could not write the boot password to {GRUB_USER_CFG}: {e}. "
                "Turn the boot menu password off for now and set it later in "
                "POM OS Admin.")
        log.info("boot menu password set")

    def _quiet_boot_menu(self) -> None:
        """Keep the boot menu hidden on this machine (see write_grub_user_cfg).

        Done at every start rather than once: bootupd writes its static
        grub.cfg at install and never again, so the snippet in the image
        reaches fresh installs only — 'boot menu was not hidden' on a
        machine that was updated to it. user.cfg is read every boot.
        """
        try:
            write_grub_user_cfg()
        except (OSError, PolicyError) as e:
            log.warning("could not quiet the boot menu: %s", e)

    # ---- Portal ----------------------------------------------------------

    def impl_Enrol(self, portal_url: str, code: str, _guardian_pw: str):
        from . import sync

        enrolment = sync.enrol(portal_url, code)
        enrolment.save()
        log.info("enrolled with %s as device %s", portal_url, enrolment.device_id)
        self.sync_now()
        return GLib.Variant("(s)", (enrolment.device_id,))

    def impl_Unenrol(self, _guardian_pw: str):
        from . import sync

        sync.ENROLMENT_PATH.unlink(missing_ok=True)
        log.info("unenrolled from the portal; local policy stands")
        return None

    def impl_SyncNow(self):
        return GLib.Variant("(b)", (self.sync_now(),))

    def impl_PortalStatus(self):
        from . import sync

        enrolment = sync.Enrolment.load()
        return GLib.Variant("(s)", (json.dumps({
            "enrolled": enrolment is not None,
            "portal_url": enrolment.portal_url if enrolment else "",
            "device_id": enrolment.device_id if enrolment else "",
            "revision": self.policy.revision,
            "source": self.policy.source,
        }),))

    def sync_now(self) -> bool:
        """Pull signed updates from the portal. True if anything was applied."""
        from . import lists, sync

        enrolment = sync.Enrolment.load()
        if enrolment is None:
            raise PolicyError("this device is not enrolled with a portal")
        client = sync.PortalClient(enrolment)

        # Lists first, and separately: they change when the web changes,
        # not when a parent changes their mind, and a failure to reach one
        # must not stop the other from arriving.
        changed = False
        try:
            bundle = client.fetch_lists(lists.portal_version())
        except sync.SyncError as e:
            log.warning("could not fetch filter lists: %s", e)
        else:
            if bundle is not None:
                written = lists.install_portal_lists(
                    bundle.get("lists") or {}, bundle.get("version", 0))
                log.info("installed portal lists v%s: %s",
                         bundle.get("version"), ", ".join(written) or "none")
                changed = bool(written)
                # The catalogue rides in the same signed document but not
                # in its body: 190 MB of database is a URL and a hash, and
                # the signature over the hash is what makes the download
                # need no trust of its own.
                manifest = bundle.get("catalog")
                if manifest:
                    from . import catalogsync

                    try:
                        count = catalogsync.update(manifest)
                    except catalogsync.CatalogError as e:
                        log.error("catalogue update refused: %s", e)
                    else:
                        if count:
                            log.info("catalogue now holds %d domains", count)
                            changed = True

        doc = client.fetch_policy(self.policy.revision)
        if doc is None:
            return changed
        incoming = Policy.from_dict(doc)
        incoming.source = "portal"
        self.policy = incoming
        # Keep the revision the portal issued: it is what replay protection
        # compares against next time.
        policy_mod.save(self.policy, bump_revision=False)
        apply_policy(self.policy)
        self._apply_mct()
        self._apply_time()
        log.info("applied portal policy revision %d", self.policy.revision)
        return True

    # ---- Session ---------------------------------------------------------

    def impl_Unlock(self, *, _uid: int):
        self.sessions.unlock(_uid)
        log.info("admin session opened for uid %d", _uid)
        return None

    def impl_Lock(self, *, _uid: int):
        self.sessions.lock(_uid)
        return None

    def impl_Status(self, *, _uid: int):
        return GLib.Variant("(bib)", (
            self.sessions.is_unlocked(_uid),
            int(self.sessions.seconds_remaining(_uid)),
            self.sessions.has_guardian(_uid, approvers(self.policy, _uid)),
        ))

    def impl_GuardianNeeded(self, *, _uid: int):
        """Who still has to approve before the caller's next protected
        change. The apps ask this rather than remember it: the approval runs
        out here, not in the window."""
        everyone = approvers(self.policy, _uid)

        def named(who) -> list[dict]:
            return [{"uid": a, "username": "" if a == SHARED else self._name_of(a)}
                    for a in who]

        return GLib.Variant("(s)", (json.dumps({
            "mode": self.policy.guardian_mode,
            "minutes": int(self.sessions.ttl // 60),
            "approvers": named(self.sessions.outstanding(_uid, everyone)),
            # Changing the guardian asks all of them again.
            "everyone": named(everyone),
        }),))

    def impl_VerifyGuardian(self, password: str, *, _uid: int):
        """The one password outstanding, whoever's it is."""
        needed = approvers(self.policy, _uid)
        waiting = self.sessions.outstanding(_uid, needed) or list(needed)
        if not waiting:
            return None
        if len(waiting) > 1:
            raise GuardianError(self._approval_wanted(waiting))
        self._approve(_uid, waiting[0], password)
        return None

    def impl_VerifyGuardianAccount(self, approver: int, password: str, *, _uid: int):
        if approver not in approvers(self.policy, _uid):
            raise GuardianError(f"{self._name_of(approver)} does not approve changes "
                                "made from this account")
        self._approve(_uid, approver, password)
        return None

    # ---- Guardian --------------------------------------------------------

    def impl_IsEnabled(self):
        return GLib.Variant("(b)", (self.policy.guardian_enabled,))

    def impl_SetGuardianPassword(self, old_password: str, new_password: str, *, _uid: int):
        """Set the shared password, change it, or go over to it from a
        guardian account. Whoever is the guardian now approves that, in a
        call just before this one or with `old_password`."""
        needed = approvers(self.policy, _uid)
        if not self.sessions.has_guardian(_uid, needed, fresh=True):
            self._take_approval(_uid, needed, old_password, fresh=True)
        self.guardian.set_password(new_password, replace=True)
        if self.policy.guardian_mode != "password":
            self.policy.guardian_enabled = True
            self.policy.guards = []
            self._save_and_apply()
        self.sessions.forget_guardians()
        return None

    def impl_SetGuardianAccounts(self, guarded: int, guardian: int, two_way: bool,
                                 passwords_json: str, *, _uid: int):
        """Make one administrator the guardian of another, or of each other.

        The other administrator types their login password (`passwords_json`,
        uid to password) for everyone of the two who is not the caller. It is
        their consent: without it, whoever opened this page first could lock
        the other out of the settings. It also shows that the guardian has a
        password and knows it, since nothing could be approved otherwise.
        """
        passwords = {int(k): str(v) for k, v in json.loads(passwords_json or "{}").items()}
        if guarded == guardian:
            raise PolicyError("an administrator cannot be their own guardian")
        for uid in (guarded, guardian):
            user = self._managed(uid)
            if not user.admin:
                raise PolicyError(f"{user.username} is not an administrator; make them "
                                  "one first")
            login = self._account_password(uid)
            if not login.is_set:
                raise PolicyError(f"{user.username} has not chosen a password yet. They "
                                  "choose one the first time they sign in")
            # A guardian who just approved this change has agreed to it.
            agreed = uid == _uid or self.sessions.has_guardian(_uid, (uid,), fresh=True)
            if not agreed and not (passwords.get(uid) and login.verify(passwords[uid])):
                raise GuardianError(f"that is not {user.username}'s password")
        self._set_guards(guarded, guardian, two_way)
        return None

    def _set_guards(self, guarded: int, guardian: int, two_way: bool) -> None:
        self.policy.guardian_enabled = True
        self.policy.guards = [{"guarded": guarded, "guardian": guardian}]
        if two_way:
            self.policy.guards.append({"guarded": guardian, "guardian": guarded})
        self._save_and_apply()
        self.guardian.clear()
        self.sessions.forget_guardians()

    def impl_DisableGuardian(self, _guardian_pw: str):
        self.policy.guardian_enabled = False
        self.policy.guards = []
        self._save_and_apply()
        self.guardian.clear()
        self.sessions.forget_guardians()
        return None


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s", stream=sys.stderr)
    return Daemon().run()


if __name__ == "__main__":
    sys.exit(main())
