package com.rohitvarma.aishare;

import android.app.Activity;
import android.content.ClipboardManager;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.WindowInsets;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

import org.json.JSONArray;
import org.json.JSONObject;

/** ai share's own screen: paste the `ai remote` link once, and it checks the Mac answers. */
public class SetupActivity extends Activity {
    private TextView status;
    private EditText link;

    private int dp(float v) {
        return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics());
    }

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(24), dp(24), dp(24), dp(24));
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            android.graphics.Insets bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.ime());
            v.setPadding(dp(24), dp(24) + bars.top, dp(24), dp(24) + bars.bottom);
            return WindowInsets.CONSUMED;
        });

        TextView title = new TextView(this);
        title.setText("ai share");
        title.setTextColor(Color.WHITE);
        title.setTextSize(28);
        title.setTypeface(title.getTypeface(), android.graphics.Typeface.BOLD);
        root.addView(title);

        TextView about = new TextView(this);
        about.setText("Share a screenshot, picture, video or text from any app, pick ai, choose a chat and send. "
                + "A chat that's working reads it after its current step.");
        about.setTextColor(0xFFB9B3D3);
        about.setTextSize(15);
        about.setPadding(0, dp(8), 0, dp(20));
        root.addView(about);

        status = new TextView(this);
        status.setTextSize(15);
        status.setPadding(0, 0, 0, dp(16));
        root.addView(status);

        link = new EditText(this);
        link.setHint("Paste the ai link (the https one from `ai remote`)");
        link.setHintTextColor(0xFF7D7699);
        link.setTextColor(Color.WHITE);
        link.setTextSize(14);
        link.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        link.setSingleLine(true);
        link.setPadding(dp(14), dp(12), dp(14), dp(12));
        link.setBackground(round(0xFF24203A, 14));
        root.addView(link, new LinearLayout.LayoutParams(-1, -2));

        LinearLayout buttons = new LinearLayout(this);
        buttons.setGravity(Gravity.END);
        buttons.setPadding(0, dp(14), 0, 0);
        Button paste = button("Paste", false);
        paste.setOnClickListener(v -> {
            ClipboardManager clip = getSystemService(ClipboardManager.class);
            if (clip != null && clip.hasPrimaryClip() && clip.getPrimaryClip().getItemCount() > 0) {
                CharSequence t = clip.getPrimaryClip().getItemAt(0).coerceToText(this);
                if (t != null) link.setText(t);
            }
        });
        Button save = button("Save and check", true);
        save.setOnClickListener(v -> {
            String[] parsed = Ai.parse(link.getText().toString());
            if (parsed == null) {
                show("That isn't an ai link: it needs the address and its ?t=…", 0xFFFF8A80);
                return;
            }
            Ai.save(this, parsed[0], parsed[1]);
            link.setText("");
            check();
        });
        LinearLayout.LayoutParams gap = new LinearLayout.LayoutParams(-2, -2);
        gap.setMarginEnd(dp(10));
        buttons.addView(paste, gap);
        buttons.addView(save);
        root.addView(buttons);
        setContentView(root);
        if (Ai.ready(this)) check();
        else show("Not set up yet.", 0xFFFFC46B);
    }

    private void check() {
        show("Checking " + Ai.base(this) + " …", 0xFFB9B3D3);
        new Thread(() -> {
            String text;
            int colour;
            try {
                JSONArray groups = Ai.get(this, "/api/chats").optJSONArray("groups");
                int n = 0;
                for (int i = 0; groups != null && i < groups.length(); i++) {
                    JSONArray chats = groups.getJSONObject(i).optJSONArray("chats");
                    n += chats == null ? 0 : chats.length();
                }
                text = "✓ Connected to " + Ai.base(this).replaceFirst("^https?://", "") + ": " + n + " chats.";
                colour = 0xFF6FDC8C;
            } catch (Exception e) {
                text = "Couldn't reach ai: " + e.getMessage();
                colour = 0xFFFF8A80;
            }
            String t = text;
            int col = colour;
            runOnUiThread(() -> show(t, col));
        }).start();
    }

    private void show(String text, int colour) {
        status.setText(text);
        status.setTextColor(colour);
    }

    private GradientDrawable round(int colour, float radius) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(colour);
        d.setCornerRadius(dp(radius));
        return d;
    }

    private Button button(String text, boolean primary) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextColor(primary ? Color.WHITE : 0xFFD6D0F0);
        b.setTextSize(15);
        b.setBackground(round(primary ? 0xFF7461F0 : 0xFF2A2542, 22));
        b.setPadding(dp(18), 0, dp(18), 0);
        b.setStateListAnimator(null);
        return b;
    }
}
