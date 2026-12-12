# Configurator controls

| Control | What it changes |
| --- | --- |
| Browse scenes | Opens a copy of a shipped template in the draft. |
| Saved scenes | Opens a scene from the checkout's top-level `config/` directory. |
| Camera & time | Edits common camera settings and the scene clock in the draft. |
| Validate (F6) | Checks the draft using the selected renderer; writes no scene. |
| Preview (F5) | Renders the draft into the private preview area. |
| Open PNG | Opens the last successful preview in a viewer on supported hosts. |
| Save copy | Saves to a new name beside the original, without selecting it. |
| Replay | Previews explicit UTC frames, edits cues, or exports a PNG sequence. |
| Review desktop Apply | Reviews and sets an eligible saved TOML for the next supported desktop start. |
| Ctrl-Q | Requests editor exit. |

Run `./scripts/xplanet.sh config --help` for command options. See the
[user guide](user-guide.md) and [scene guide](declarative-scenes.md)
for inputs, recovery, and desktop behavior. See the
[renderer scene reference](https://github.com/blogabe/xplanet-renderer/blob/main/docs/scene-files.md)
for field meanings and limits.
