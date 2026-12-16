THEOS = /var/mobile/theos
SHELL = /var/jb/usr/bin/bash
TARGET = iphone:clang:16.5:16.5
ARCHS = arm64
THEOS_PACKAGE_SCHEME = rootless

include $(THEOS)/makefiles/common.mk

APPLICATION_NAME = VoicePaste
VoicePaste_SWIFT_FILES = VoicePasteApp.swift ContentView.swift RemoteModel.swift ConnectView.swift Discovery.swift PhoneMic.swift
VoicePaste_FRAMEWORKS = UIKit SwiftUI Foundation Combine AVFoundation
VoicePaste_INSTALL_PATH = /Applications
VoicePaste_SWIFTFLAGS = -parse-as-library

include $(THEOS_MAKE_PATH)/application.mk
