set -euo pipefail
export JAVA_HOME=~/workspace/toolchain/jdk
export PATH=$JAVA_HOME/bin:$PATH
SDK=~/workspace/toolchain/android-sdk
BT=$SDK/build-tools/35.0.0
PROJ=~/workspace/phone-agent/playmaker2
OUT=$PROJ/app/build/manual
rm -rf "$OUT"; mkdir -p "$OUT/res" "$OUT/classes" "$OUT/dex"
echo "== aapt2 compile =="
$BT/aapt2 compile --dir $PROJ/app/src/main/res -o $OUT/res/res.zip
sed "s/<manifest /<manifest package=\"com.arponitis.playmaker2\" /" $PROJ/app/src/main/AndroidManifest.xml > $OUT/AndroidManifest.xml
echo "== aapt2 link =="
$BT/aapt2 link -o $OUT/app-unsigned.apk \
  -I $SDK/platforms/android-35/android.jar \
  --manifest $OUT/AndroidManifest.xml \
  --min-sdk-version 29 --target-sdk-version 35 \
  --version-code 5 --version-name 0.5.0-m4 \
  $OUT/res/res.zip
echo "== kotlinc =="
~/workspace/toolchain/kotlinc/bin/kotlinc \
  -classpath $SDK/platforms/android-35/android.jar \
  -jvm-target 17 -d $OUT/classes \
  $PROJ/app/src/main/java/com/arponitis/playmaker2/*.kt
echo "== d8 =="
find $OUT/classes -name '*.class' > $OUT/classes.txt
$BT/d8 --lib $SDK/platforms/android-35/android.jar --min-api 29 \
  --output $OUT/dex @$OUT/classes.txt \
  ~/workspace/toolchain/kotlinc/lib/kotlin-stdlib.jar
echo "== package =="
cd $OUT/dex && zip -q $OUT/app-unsigned.apk classes.dex
$BT/zipalign -f -p 4 $OUT/app-unsigned.apk $OUT/app-aligned.apk
# Debug keystore lives OUTSIDE $OUT (which is wiped each build) so the
# signing key is stable across manual builds and `adb install -r` works.
KEYSTORE=$PROJ/app/build/debug.keystore
mkdir -p $PROJ/app/build
if [ ! -f $KEYSTORE ]; then
  keytool -genkeypair -keystore $KEYSTORE -storepass android -keypass android \
    -alias androiddebugkey -keyalg RSA -keysize 2048 -validity 10000 \
    -dname "CN=Android Debug,O=PlayMaker,C=US" >/dev/null 2>&1
fi
mkdir -p $PROJ/app/build/outputs/apk/debug
$BT/apksigner sign --ks $KEYSTORE --ks-pass pass:android --key-pass pass:android \
  --out $PROJ/app/build/outputs/apk/debug/app-debug.apk $OUT/app-aligned.apk
$BT/apksigner verify --verbose $PROJ/app/build/outputs/apk/debug/app-debug.apk | head -5
$BT/aapt2 dump badging $PROJ/app/build/outputs/apk/debug/app-debug.apk | head -8
ls -lh $PROJ/app/build/outputs/apk/debug/app-debug.apk
