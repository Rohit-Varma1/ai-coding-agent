package com.rohitvarma.aishare;

import android.app.Activity;
import android.content.ContentResolver;
import android.content.Intent;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.ImageDecoder;
import android.graphics.Outline;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.OpenableColumns;
import android.text.Editable;
import android.text.InputType;
import android.text.SpannableStringBuilder;
import android.text.Spanned;
import android.text.TextUtils;
import android.text.TextWatcher;
import android.text.style.ForegroundColorSpan;
import android.util.Base64;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.ViewOutlineProvider;
import android.view.WindowInsets;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.HorizontalScrollView;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/** Android's Share menu -> "ai": the pictures, videos or text shared, a chat to pick, a line to add, Send. */
public class ShareActivity extends Activity {
    private static final Set<String> AS_IS = Set.of("image/png", "image/jpeg", "image/webp", "image/gif");
    private static final Set<String> VIDEOS = Set.of("video/mp4", "video/quicktime", "video/webm",
            "video/x-matroska", "video/3gpp", "video/x-m4v");
    private static final int AS_IS_BYTES = 11_000_000;  // the Mac takes pictures up to 12 MB (webapp.PICTURE_BYTES)

    private final List<Uri> items = new ArrayList<>();
    private final List<Row> rows = new ArrayList<>();
    private final Handler main = new Handler(Looper.getMainLooper());
    private LinearLayout sheet, list;
    private EditText search, message;
    private Button send;
    private TextView note;
    private Row chosen;
    private boolean sending, sentAlready;

    private static final class Row {
        String id, name, project;
        View view;
        TextView header;
    }

    private int dp(float v) {
        return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics());
    }

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        if (!Ai.ready(this)) {
            startActivity(new Intent(this, SetupActivity.class));
            finish();
            return;
        }
        Intent in = getIntent();
        if (Intent.ACTION_SEND_MULTIPLE.equals(in.getAction())) {
            ArrayList<Uri> many = in.getParcelableArrayListExtra(Intent.EXTRA_STREAM, Uri.class);
            if (many != null) items.addAll(many);
        } else {
            Uri one = in.getParcelableExtra(Intent.EXTRA_STREAM, Uri.class);
            if (one != null) items.add(one);
        }
        build(in.getStringExtra(Intent.EXTRA_TEXT));
        loadChats();
    }

    // ---- the sheet ----

    private void build(String sharedText) {
        FrameLayout root = new FrameLayout(this);
        root.setOnClickListener(v -> { if (!sending) finish(); });  // a tap above the sheet closes it
        sheet = new LinearLayout(this);
        sheet.setOrientation(LinearLayout.VERTICAL);
        sheet.setClickable(true);
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(0xFF1B1729);
        float r = dp(28);
        bg.setCornerRadii(new float[]{r, r, r, r, 0, 0, 0, 0});
        sheet.setBackground(bg);
        int maxHeight = (int) (getResources().getDisplayMetrics().heightPixels * 0.86f);
        FrameLayout.LayoutParams at = new FrameLayout.LayoutParams(-1, -2, Gravity.BOTTOM);
        root.addView(sheet, at);
        // Edge to edge: the sheet runs under the navigation bar and keyboard and pads itself above them, so with the
        // keyboard up the chat list shrinks instead of the sheet moving off the top.
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            android.graphics.Insets bottom = insets.getInsets(WindowInsets.Type.navigationBars() | WindowInsets.Type.ime());
            int top = insets.getInsets(WindowInsets.Type.statusBars()).top;
            sheet.setPadding(dp(18), dp(10), dp(18), dp(14) + bottom.bottom);
            if (!sentAlready) {
                int screen = getResources().getDisplayMetrics().heightPixels;
                ViewGroup.LayoutParams lp = sheet.getLayoutParams();
                int want = Math.min(maxHeight, screen - top - dp(16));
                if (lp.height != want) { lp.height = want; sheet.setLayoutParams(lp); }
            }
            return WindowInsets.CONSUMED;
        });

        View handle = new View(this);
        handle.setBackground(round(0xFF3A3452, 3));
        LinearLayout.LayoutParams hp = new LinearLayout.LayoutParams(dp(36), dp(5));
        hp.gravity = Gravity.CENTER_HORIZONTAL;
        hp.bottomMargin = dp(12);
        sheet.addView(handle, hp);

        TextView title = new TextView(this);
        title.setText(items.isEmpty() ? "Send to a chat" : "Send " + count() + " to a chat");
        title.setTextColor(Color.WHITE);
        title.setTextSize(19);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        sheet.addView(title);

        if (!items.isEmpty()) {
            HorizontalScrollView strip = new HorizontalScrollView(this);
            strip.setHorizontalScrollBarEnabled(false);
            LinearLayout thumbs = new LinearLayout(this);
            strip.addView(thumbs);
            for (Uri u : items) thumbs.addView(thumb(u));
            LinearLayout.LayoutParams sp = new LinearLayout.LayoutParams(-1, -2);
            sp.topMargin = dp(12);
            sheet.addView(strip, sp);
        }

        search = field("Search chats", false);
        search.addTextChangedListener(new TextWatcher() {
            public void beforeTextChanged(CharSequence s, int a, int b, int c) {}
            public void onTextChanged(CharSequence s, int a, int b, int c) {}
            public void afterTextChanged(Editable s) { filter(s.toString()); }
        });
        LinearLayout.LayoutParams fp = new LinearLayout.LayoutParams(-1, -2);
        fp.topMargin = dp(14);
        sheet.addView(search, fp);

        ScrollView scroll = new ScrollView(this);
        scroll.setVerticalFadingEdgeEnabled(true);
        scroll.setFadingEdgeLength(dp(18));
        list = new LinearLayout(this);
        list.setOrientation(LinearLayout.VERTICAL);
        list.setPadding(0, dp(4), 0, dp(4));
        scroll.addView(list);
        note = text("Loading your chats…", 14, 0xFFB9B3D3);
        note.setPadding(dp(4), dp(16), dp(4), dp(16));
        list.addView(note);
        sheet.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1f));

        message = field("Add a message (optional)", true);
        if (sharedText != null) message.setText(sharedText);
        LinearLayout.LayoutParams mp = new LinearLayout.LayoutParams(-1, -2);
        mp.topMargin = dp(10);
        sheet.addView(message, mp);

        send = new Button(this);
        send.setAllCaps(false);
        send.setTextSize(16);
        send.setTextColor(Color.WHITE);
        send.setTypeface(Typeface.DEFAULT_BOLD);
        send.setBackground(round(0xFF7461F0, 24));
        send.setStateListAnimator(null);
        send.setOnClickListener(v -> sendIt());
        LinearLayout.LayoutParams bp = new LinearLayout.LayoutParams(-1, dp(50));
        bp.topMargin = dp(12);
        sheet.addView(send, bp);
        pick(null);
        setContentView(root);
    }

    private String count() {
        int pics = 0, vids = 0;
        for (Uri u : items) if (String.valueOf(getContentResolver().getType(u)).startsWith("video/")) vids++; else pics++;
        List<String> parts = new ArrayList<>();
        if (pics > 0) parts.add(pics == 1 ? "picture" : pics + " pictures");
        if (vids > 0) parts.add(vids == 1 ? "video" : vids + " videos");
        return TextUtils.join(" and ", parts);
    }

    private View thumb(Uri u) {
        ImageView img = new ImageView(this);
        img.setScaleType(ImageView.ScaleType.CENTER_CROP);
        img.setBackground(round(0xFF24203A, 14));
        img.setOutlineProvider(new ViewOutlineProvider() {
            @Override public void getOutline(View v, Outline o) { o.setRoundRect(0, 0, v.getWidth(), v.getHeight(), dp(14)); }
        });
        img.setClipToOutline(true);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(76), dp(104));
        lp.setMarginEnd(dp(8));
        img.setLayoutParams(lp);
        new Thread(() -> {
            try {
                Bitmap b;
                if (String.valueOf(getContentResolver().getType(u)).startsWith("video/")) {
                    b = getContentResolver().loadThumbnail(u, new android.util.Size(dp(152), dp(208)), null);
                } else {
                    b = ImageDecoder.decodeBitmap(ImageDecoder.createSource(getContentResolver(), u), (d, info, s) -> {
                        int w = info.getSize().getWidth(), h = info.getSize().getHeight();
                        float k = Math.min(1f, dp(208) / (float) Math.max(1, Math.min(w, h)));
                        d.setTargetSize(Math.max(1, (int) (w * k)), Math.max(1, (int) (h * k)));
                    });
                }
                main.post(() -> img.setImageBitmap(b));
            } catch (Exception ignored) {
                // a picture it can't preview still goes; the Mac says if it can't read it
            }
        }).start();
        return img;
    }

    // ---- the chats ----

    private void loadChats() {
        new Thread(() -> {
            try {
                JSONArray groups = Ai.get(this, "/api/chats").optJSONArray("groups");
                main.post(() -> show(groups));
            } catch (Exception e) {
                main.post(() -> note.setText("Couldn't reach ai on the Mac: " + e.getMessage()));
            }
        }).start();
    }

    private void show(JSONArray groups) {
        list.removeAllViews();
        rows.clear();
        Set<String> seen = new HashSet<>();
        for (int g = 0; groups != null && g < groups.length(); g++) {
            JSONObject group = groups.optJSONObject(g);
            JSONArray chats = group == null ? null : group.optJSONArray("chats");
            if (chats == null || chats.length() == 0) continue;
            TextView header = null;
            for (int i = 0; i < chats.length(); i++) {
                JSONObject c = chats.optJSONObject(i);
                // a Claude app chat is carried on as a copy (and may ask about cost first): not from here
                if (c == null || "app".equals(c.optString("kind")) || !seen.add(c.optString("id"))) continue;
                if (header == null) {
                    header = text(group.optString("name").toUpperCase(), 11.5f, 0xFF8A83A8);
                    header.setLetterSpacing(0.08f);
                    header.setTypeface(Typeface.DEFAULT_BOLD);
                    header.setPadding(dp(4), dp(rows.isEmpty() ? 6 : 16), 0, dp(6));
                    list.addView(header);
                }
                Row row = new Row();
                row.id = c.optString("id");
                row.name = c.optString("name", "Chat");
                row.project = c.optString("project");
                row.header = header;
                row.view = rowView(row, c);
                rows.add(row);
                list.addView(row.view);
            }
        }
        if (rows.isEmpty()) {
            note.setText("No chats to send to yet.");
            list.addView(note);
        }
    }

    private View rowView(Row row, JSONObject c) {
        LinearLayout v = new LinearLayout(this);
        v.setGravity(Gravity.CENTER_VERTICAL);
        v.setPadding(dp(8), dp(9), dp(10), dp(9));
        TextView avatar = text(Ai.initials(row.project), 14, Color.WHITE);
        avatar.setGravity(Gravity.CENTER);
        avatar.setTypeface(Typeface.DEFAULT_BOLD);
        GradientDrawable dot = new GradientDrawable();
        dot.setShape(GradientDrawable.OVAL);
        dot.setColor(Ai.colour(row.project));
        avatar.setBackground(dot);
        v.addView(avatar, new LinearLayout.LayoutParams(dp(40), dp(40)));

        LinearLayout words = new LinearLayout(this);
        words.setOrientation(LinearLayout.VERTICAL);
        words.setPadding(dp(12), 0, 0, 0);
        TextView name = text(row.name, 15.5f, Color.WHITE);
        name.setSingleLine(true);
        name.setEllipsize(TextUtils.TruncateAt.END);
        words.addView(name);

        SpannableStringBuilder sub = new SpannableStringBuilder(row.project);
        String state = c.optString("state");
        if ("running".equals(state)) tag(sub, "Working", 0xFF6FDC8C);
        else if (c.optBoolean("need")) tag(sub, "Needs you", 0xFFFFC46B);
        if ("chatgpt".equals(c.optString("engine"))) tag(sub, "ChatGPT", 0xFF7FD6C2);
        TextView under = text("", 13, 0xFF9A93B8);
        under.setText(sub);
        under.setSingleLine(true);
        under.setEllipsize(TextUtils.TruncateAt.END);
        words.addView(under);
        v.addView(words, new LinearLayout.LayoutParams(0, -2, 1f));
        v.setOnClickListener(x -> pick(row));
        return v;
    }

    private static void tag(SpannableStringBuilder sub, String what, int colour) {
        sub.append("  ·  ");
        int start = sub.length();
        sub.append(what);
        sub.setSpan(new ForegroundColorSpan(colour), start, sub.length(), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE);
    }

    private void filter(String query) {
        String q = query.trim().toLowerCase();
        Set<TextView> shown = new HashSet<>();
        for (Row row : rows) {
            boolean on = q.isEmpty() || row.name.toLowerCase().contains(q) || row.project.toLowerCase().contains(q);
            row.view.setVisibility(on ? View.VISIBLE : View.GONE);
            if (on) shown.add(row.header);
        }
        for (Row row : rows) row.header.setVisibility(shown.contains(row.header) ? View.VISIBLE : View.GONE);
    }

    private void pick(Row row) {
        chosen = row;
        for (Row r : rows) r.view.setBackground(r == row ? round(0xFF2E2754, 16) : null);
        send.setEnabled(row != null);
        send.setAlpha(row != null ? 1f : 0.45f);
        send.setText(row == null ? "Pick a chat" : "Send to " + shorten(row.name, 28));
    }

    private static String shorten(String s, int n) {
        return s.length() <= n ? s : s.substring(0, n - 1).trim() + "…";
    }

    // ---- sending ----

    private void sendIt() {
        if (chosen == null || sending) return;
        Row to = chosen;
        String words = message.getText().toString().trim();
        if (items.isEmpty() && words.isEmpty()) {
            message.setError("Type something to send");
            return;
        }
        sending = true;
        send.setEnabled(false);
        send.setText("Sending…");
        new Thread(() -> {
            try {
                JSONArray pictures = new JSONArray(), videos = new JSONArray();
                for (Uri u : items) {
                    String type = String.valueOf(getContentResolver().getType(u));
                    if (type.startsWith("video/")) {
                        if (!VIDEOS.contains(type)) throw new IOException("That video type (" + type + ") can't be sent.");
                        main.post(() -> send.setText("Sending the video…"));
                        try (InputStream in = getContentResolver().openInputStream(u)) {
                            JSONObject up = Ai.postStream(this, "/api/upload", type, in, size(u));
                            videos.put(up.getString("video"));
                        }
                    } else {
                        pictures.put(dataUrl(u, type));
                    }
                }
                JSONObject body = new JSONObject();
                body.put("text", words);
                body.put("mode", "auto");
                body.put("pictures", pictures);
                body.put("videos", videos);
                JSONObject reply = Ai.postJson(this, "/api/chat/" + Uri.encode(to.id) + "/send", body);
                String go = reply.optString("go", to.id);
                main.post(() -> done(to, go, reply.optString("msg")));
            } catch (Exception e) {
                main.post(() -> {
                    sending = false;
                    pick(to);
                    send.setText("Try again");
                    note.setText(e.getMessage());
                    note.setTextColor(0xFFFF8A80);
                    if (note.getParent() == null) list.addView(note, 0);
                });
            }
        }).start();
    }

    private long size(Uri u) throws IOException {
        try (Cursor c = getContentResolver().query(u, new String[]{OpenableColumns.SIZE}, null, null, null)) {
            if (c != null && c.moveToFirst() && !c.isNull(0)) return c.getLong(0);
        }
        throw new IOException("Couldn't tell how big that video is.");
    }

    /** A picture as the page sends one: as it is when the Mac reads it, else re-drawn as a JPEG (at most 2560 px). */
    private String dataUrl(Uri u, String type) throws IOException {
        ContentResolver cr = getContentResolver();
        if (AS_IS.contains(type)) {
            try (InputStream in = cr.openInputStream(u)) {
                ByteArrayOutputStream all = new ByteArrayOutputStream();
                byte[] buf = new byte[1 << 16];
                for (int n; in != null && (n = in.read(buf)) > 0 && all.size() <= AS_IS_BYTES; ) all.write(buf, 0, n);
                if (all.size() <= AS_IS_BYTES) {
                    return "data:" + type + ";base64," + Base64.encodeToString(all.toByteArray(), Base64.NO_WRAP);
                }
            }
        }
        Bitmap b = ImageDecoder.decodeBitmap(ImageDecoder.createSource(cr, u), (d, info, s) -> {
            int w = info.getSize().getWidth(), h = info.getSize().getHeight();
            float k = Math.min(1f, 2560f / Math.max(w, h));
            d.setTargetSize(Math.max(1, (int) (w * k)), Math.max(1, (int) (h * k)));
        });
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        b.compress(Bitmap.CompressFormat.JPEG, 90, out);
        return "data:image/jpeg;base64," + Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP);
    }

    private void done(Row to, String chat, String said) {
        sentAlready = true;
        sheet.removeAllViews();
        sheet.getLayoutParams().height = ViewGroup.LayoutParams.WRAP_CONTENT;
        sheet.requestLayout();
        TextView tick = text("✓", 30, 0xFF6FDC8C);
        tick.setGravity(Gravity.CENTER);
        sheet.addView(tick, new LinearLayout.LayoutParams(-1, -2));
        TextView head = text("Sent to " + to.name, 18, Color.WHITE);
        head.setGravity(Gravity.CENTER);
        head.setTypeface(Typeface.DEFAULT_BOLD);
        sheet.addView(head, new LinearLayout.LayoutParams(-1, -2));
        if (said != null && !said.isEmpty()) {
            TextView sub = text(said, 14, 0xFFB9B3D3);
            sub.setGravity(Gravity.CENTER);
            sub.setPadding(0, dp(4), 0, 0);
            sheet.addView(sub, new LinearLayout.LayoutParams(-1, -2));
        }
        LinearLayout buttons = new LinearLayout(this);
        buttons.setPadding(0, dp(18), 0, 0);
        Button open = new Button(this);
        open.setText("Open chat");
        Button close = new Button(this);
        close.setText("Done");
        for (Button b : new Button[]{open, close}) {
            b.setAllCaps(false);
            b.setTextSize(15);
            b.setTextColor(Color.WHITE);
            b.setStateListAnimator(null);
        }
        open.setBackground(round(0xFF7461F0, 22));
        close.setBackground(round(0xFF2A2542, 22));
        LinearLayout.LayoutParams half = new LinearLayout.LayoutParams(0, dp(48), 1f);
        half.setMarginEnd(dp(10));
        buttons.addView(close, half);
        buttons.addView(open, new LinearLayout.LayoutParams(0, dp(48), 1f));
        sheet.addView(buttons, new LinearLayout.LayoutParams(-1, -2));
        Runnable leave = this::finish;
        main.postDelayed(leave, 4000);  // closes by itself, as a share does
        open.setOnClickListener(v -> {
            main.removeCallbacks(leave);
            try {
                startActivity(new Intent(Intent.ACTION_VIEW, Ai.chatPage(this, chat)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            } catch (Exception ignored) {
                // no browser or ai app for the link: nothing to open
            }
            finish();
        });
        close.setOnClickListener(v -> { main.removeCallbacks(leave); finish(); });
    }

    // ---- small pieces ----

    private TextView text(String s, float size, int colour) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextSize(size);
        t.setTextColor(colour);
        return t;
    }

    private EditText field(String hint, boolean multi) {
        EditText e = new EditText(this);
        e.setHint(hint);
        e.setHintTextColor(0xFF7D7699);
        e.setTextColor(Color.WHITE);
        e.setTextSize(15);
        e.setPadding(dp(14), dp(11), dp(14), dp(11));
        e.setBackground(round(0xFF24203A, 16));
        if (multi) {
            e.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES);
            e.setMaxLines(4);
        } else {
            e.setSingleLine(true);
        }
        return e;
    }

    private GradientDrawable round(int colour, float radius) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(colour);
        d.setCornerRadius(dp(radius));
        return d;
    }
}
