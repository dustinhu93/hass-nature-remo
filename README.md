# Home Assistant integration for Nature Remo

Yet another [Home Assistant](https://www.home-assistant.io) component for [Nature Remo](https://en.nature.global/en/).

⚠️This integration is neither Nature Remo official nor Home Assistant official. **Use at your own risk.** ⚠️

<img src="./assets/screenshot_1.png" width="600"><img src="./assets/screenshot_2.png" width="200">

## Supported features

- [x] Air Conditionar
  - [x] Set mode (e.g. cool, warm, blow etc.)
  - [x] Set temperature
  - [x] Set fan mode
  - [x] Set swing mode
  - [x] Show current temperature
  - [x] Remember previous target temperatures when switching modes back and forth
- [x] Energy Sensor (Nature Remo E/E Lite)
  - [x] Fetch current power usage
  - [x] Fetch total energy usage
- [x] Switch
- [x] Light
- [x] TV
- [x] Others
  - [x] Fetch sensor data
  - [ ] Learn IR command
  - [x] Send IR command
  - [x] Delete IR command

Requires Home Assistant 2026.11 or later.

### Relation to the official integration

Since 2026.11, Home Assistant includes an [official Nature Remo integration](https://www.home-assistant.io/integrations/nature_remo), which only provides sensors. Both use the domain `nature_remo`, so while this one is installed it replaces the official one. The two don't share configuration or entities: to switch, delete the integration entry first and set it up again afterwards.

## Installation

### Manual Install

1. Download this repository
1. Create `custom_components/nature_remo` folder at your config directory
1. Copy files into it (Just drag&drop whole files would be fine)

```
{path_to_your_config}
├── configuration.yaml
└── custom_components
    └── nature_remo
        ├── __init__.py
        ├── manifest.json
        ├── ...
        └── translations
```

### Install via git submodule

If you have set up git, you can also install this component by adding submodule to your git repository.

```sh
git submodule add https://github.com/vwt12eh8/hass-nature-remo.git {path_to_custom_component}/nature_remo
```

## Configuration

1. Go to https://home.nature.global and sign in/up
1. Generate access token
1. [Add integration](https://my.home-assistant.io/redirect/config_flow_start?domain=nature_remo)

To replace the access token later, choose "Reconfigure" in the menu of the integration entry.

## Development

Tests need Python 3.14.

```sh
pip install -r requirements_test.txt
pytest
```
