#ifndef __GUI_H
#define __GUI_H

#include "Adafruit_GFX.h"

typedef enum {
    MODE_PICTURE = 0,
    MODE_CALENDAR = 1,
    MODE_CLOCK = 2,
    MODE_DAILY_INFO = 3,
    MODE_CODEX_DASHBOARD = 4,
} display_mode_t;

typedef struct {
    display_mode_t mode;
    uint16_t color;
    uint16_t width;
    uint16_t height;
    uint32_t timestamp;
    uint8_t week_start;  // 0: Sunday, 1: Monday
    int8_t temperature;
    float voltage;
    char ssid[20];
} gui_data_t;

#define DAILY_INFO_WEATHER_MAX 60
#define DAILY_INFO_TODO_MAX    80
#define DAILY_INFO_QUOTE_MAX  100

typedef struct {
    char weather[DAILY_INFO_WEATHER_MAX + 1];
    char todo[DAILY_INFO_TODO_MAX + 1];
    char quote[DAILY_INFO_QUOTE_MAX + 1];
    uint8_t data_valid;
} daily_info_data_t;

#define CODEX_RESET_MAX       24
#define CODEX_SYNC_MAX        20
#define CODEX_TASK_TITLE_MAX  48
#define CODEX_TASK_COUNT       3

typedef enum {
    CODEX_TASK_EMPTY = 0,
    CODEX_TASK_RUNNING = 1,
    CODEX_TASK_COMPLETED = 2,
    CODEX_TASK_FAILED = 3,
    CODEX_TASK_INTERRUPTED = 4,
} codex_task_status_t;

typedef struct {
    uint8_t status;
    char title[CODEX_TASK_TITLE_MAX + 1];
} codex_task_data_t;

typedef struct {
    uint8_t remaining_percent;
    uint8_t used_percent;
    uint8_t window_hours;
    uint8_t stale;
    uint8_t privacy;
    char reset_at[CODEX_RESET_MAX + 1];
    char synced_at[CODEX_SYNC_MAX + 1];
    codex_task_data_t tasks[CODEX_TASK_COUNT];
    uint8_t data_valid;
} codex_dashboard_data_t;

void DrawGUI(gui_data_t* data, daily_info_data_t* daily_info, codex_dashboard_data_t* codex_dashboard,
             buffer_callback callback, void* callback_data);

#endif
