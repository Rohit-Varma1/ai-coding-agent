package com.rohitvarma.aishare;

import android.content.Context;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.Uri;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;

/** The link to ai on the Mac (its address and secret, from the `ai remote` link) and calls to its web API. */
final class Ai {
    private Ai() {}

    private static SharedPreferences prefs(Context c) {
        return c.getSharedPreferences("ai", Context.MODE_PRIVATE);
    }

    static String base(Context c) { return prefs(c).getString("base", ""); }

    static boolean ready(Context c) {
        return !base(c).isEmpty() && !prefs(c).getString("token", "").isEmpty();
    }

    /** "https://host:8443/?t=SECRET" (any page of ai with its ?t=) -> {address, secret}, or null. */
    static String[] parse(String link) {
        if (link == null) return null;
        String text = link.trim();
        int start = Math.max(text.indexOf("https://"), -1);
        if (start < 0) start = text.indexOf("http://");
        if (start < 0) return null;
        Uri u = Uri.parse(text.substring(start).split("\\s")[0]);
        String token = u.getQueryParameter("t");
        if (u.getHost() == null || token == null || token.isEmpty()) return null;
        String base = u.getScheme() + "://" + u.getHost() + (u.getPort() > 0 ? ":" + u.getPort() : "");
        return new String[]{base, token};
    }

    static void save(Context c, String base, String token) {
        prefs(c).edit().putString("base", base).putString("token", token).apply();
    }

    /** The page's own address for a chat (no secret: the ai app on the phone is signed in already). */
    static Uri chatPage(Context c, String chat) {
        return Uri.parse(base(c) + "/c/" + Uri.encode(chat));
    }

    private static HttpURLConnection open(Context c, String method, String path) throws IOException {
        String token = prefs(c).getString("token", "");
        URL url = new URL(base(c) + path + (path.contains("?") ? "&" : "?") + "t="
                + URLEncoder.encode(token, StandardCharsets.UTF_8));
        HttpURLConnection http = (HttpURLConnection) url.openConnection();
        http.setRequestMethod(method);
        http.setConnectTimeout(10_000);
        http.setReadTimeout(180_000);  // a video is read and checked on the Mac before it answers
        return http;
    }

    static JSONObject get(Context c, String path) throws IOException {
        return answer(open(c, "GET", path));
    }

    static JSONObject postJson(Context c, String path, JSONObject body) throws IOException {
        byte[] bytes = body.toString().getBytes(StandardCharsets.UTF_8);
        HttpURLConnection http = open(c, "POST", path);
        http.setDoOutput(true);
        http.setRequestProperty("Content-Type", "application/json");
        http.setFixedLengthStreamingMode(bytes.length);
        try (OutputStream out = http.getOutputStream()) {
            out.write(bytes);
        }
        return answer(http);
    }

    /** A video streamed to /api/upload, as the page's + button sends one; its name for the message. */
    static JSONObject postStream(Context c, String path, String type, InputStream in, long length) throws IOException {
        HttpURLConnection http = open(c, "POST", path);
        http.setDoOutput(true);
        http.setRequestProperty("Content-Type", type);
        http.setFixedLengthStreamingMode(length);
        try (OutputStream out = http.getOutputStream()) {
            byte[] buf = new byte[1 << 16];
            for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
        }
        return answer(http);
    }

    private static JSONObject answer(HttpURLConnection http) throws IOException {
        int code = http.getResponseCode();
        InputStream in = code >= 400 ? http.getErrorStream() : http.getInputStream();
        String text = "";
        if (in != null) {
            ByteArrayOutputStream all = new ByteArrayOutputStream();
            byte[] buf = new byte[1 << 14];
            for (int n; (n = in.read(buf)) > 0; ) all.write(buf, 0, n);
            text = all.toString(StandardCharsets.UTF_8.name());
        }
        JSONObject json;
        try {
            json = new JSONObject(text);
        } catch (JSONException e) {
            json = new JSONObject();
        }
        if (code >= 400) {
            String msg = json.optString("msg");
            if (msg.isEmpty()) msg = code == 403 ? "The Mac refused the link: paste the ai link again in ai share."
                    : "The Mac answered " + code + ".";
            throw new IOException(msg);
        }
        return json;
    }

    /** A project's colour, the same for it everywhere in this app. */
    static int colour(String project) {
        float hue = (project == null ? 0 : (project.hashCode() & 0x7fffffff) % 360);
        return Color.HSVToColor(new float[]{hue, 0.55f, 0.62f});
    }

    /** "GestureControl" -> "GC", "Status Bar Date" -> "SB", "ai" -> "AI". */
    static String initials(String project) {
        if (project == null || project.isEmpty()) return "?";
        StringBuilder out = new StringBuilder();
        String[] words = project.trim().split("[\\s_-]+");
        if (words.length > 1) {
            for (String w : words) if (!w.isEmpty() && out.length() < 2) out.append(Character.toUpperCase(w.charAt(0)));
        } else {
            for (int i = 0; i < project.length() && out.length() < 2; i++) {
                char ch = project.charAt(i);
                if (i == 0 || Character.isUpperCase(ch)) out.append(Character.toUpperCase(ch));
            }
            if (out.length() < 2 && project.length() > 1) out.append(Character.toUpperCase(project.charAt(1)));
        }
        return out.toString();
    }
}
