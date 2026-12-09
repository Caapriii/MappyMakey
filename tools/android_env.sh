# Sourced, not run: `. tools/android_env.sh` before any Gradle or sdkmanager command.
#
# The toolchain lives outside the repo on purpose. Gradle and `sdkmanager` break on
# spaces in a path — this checkout is `/media/Bluey/Git Related Nonsense/MappyMakey`,
# and the first attempt died with `Could not find or load main class Related`.
MM_TOOLCHAIN="${MM_TOOLCHAIN:-$HOME/mm-toolchain}"

export JAVA_HOME="$MM_TOOLCHAIN/jdk"
export ANDROID_HOME="$MM_TOOLCHAIN/sdk"
export ANDROID_SDK_ROOT="$ANDROID_HOME"
export PATH="$JAVA_HOME/bin:$ANDROID_HOME/platform-tools:$ANDROID_HOME/cmdline-tools/latest/bin:$PATH"
