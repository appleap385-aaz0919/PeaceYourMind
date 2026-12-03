# Add project specific ProGuard rules here.
# You can control the set of applied configuration files using the
# proguardFiles setting in build.gradle.
#
# For more details, see
#   http://developer.android.com/guide/developing/tools/proguard.html

# If your project uses WebView with JS, uncomment the following
# and specify the fully qualified class name to the JavaScript interface
# class:
#-keepclassmembers class fqcn.of.javascript.interface.for.webview {
#   public *;
#}

# ⛔ Capacitor 어노테이션 타입을 지킨다 (HANDOFF 2.151)
#   R8 full mode는 구현 클래스가 없는 인터페이스를 "만들어질 수 없다"고 보고,
#   그 타입의 필드를 지우고 값을 null로 접는다. 어노테이션 객체는 런타임이 만든다.
#   2026-12-02 첫 102 빌드에서 PluginHandle.pluginAnnotation이 null로 접혀
#   알림 checkPermissions가 시작 직후 NullPointerException으로 앱을 죽였다.
-keep @interface com.getcapacitor.annotation.** { *; }
-keep @interface com.getcapacitor.PluginMethod { *; }
-keep @interface com.getcapacitor.NativePlugin { *; }

# 충돌 보고의 줄 번호를 남긴다. 이름은 AAB에 든 매핑 파일로 Play가 되돌린다.
-keepattributes SourceFile,LineNumberTable
-renamesourcefileattribute SourceFile
