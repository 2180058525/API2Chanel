/// Beacon Notion listener. The PAT is the only operator-supplied field.
function ListenerUI(mode_create)
{
    let spacer1 = form.create_vspacer();
    let labelToken = form.create_label("Notion Personal Access Token:");
    let textToken = form.create_textline("");
    textToken.setPlaceholder("secret_... / ntn_...");

    let note = form.create_label("Root, Agent, Uplink, DownLink and Block IDs are discovered automatically.");
    let spacer2 = form.create_vspacer();

    let layout = form.create_gridlayout();
    layout.addWidget(spacer1,   0, 0, 1, 2);
    layout.addWidget(labelToken,1, 0, 1, 1);
    layout.addWidget(textToken, 1, 1, 1, 1);
    layout.addWidget(note,      2, 0, 1, 2);
    layout.addWidget(spacer2,   3, 0, 1, 2);

    let container = form.create_container();
    container.put("access_token", textToken);

    if (mode_create === false) {
        let conf = ax.parse_listener_config();
        textToken.setText(conf.access_token);
    }

    let panel = form.create_panel();
    panel.setLayout(layout);
    return { ui_panel: panel, ui_container: container, ui_height: 180, ui_width: 620 };
}
