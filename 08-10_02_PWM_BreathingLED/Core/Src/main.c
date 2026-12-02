/* USER CODE BEGIN Header */
/**
  ******************************************************************************
  * @file           : main.c
  * @brief          : Lab 4 - TIM10 CH1 PWM on PF6, key selects steady/blink/breathe
  ******************************************************************************
  * @attention
  *
  * Copyright (c) 2026 STMicroelectronics.
  * All rights reserved.
  *
  * This software is licensed under terms that can be found in the LICENSE file
  * in the root directory of this software component.
  * If no LICENSE file comes with this software, it is provided AS-IS.
  *
  ******************************************************************************
  */
/* USER CODE END Header */
/* Includes ------------------------------------------------------------------*/
#include "main.h"
#include "tim.h"
#include "gpio.h"

/* Private includes ----------------------------------------------------------*/
/* USER CODE BEGIN Includes */

/* USER CODE END Includes */

/* Private typedef -----------------------------------------------------------*/
/* USER CODE BEGIN PTD */

/* USER CODE END PTD */

/* Private define ------------------------------------------------------------*/
/* USER CODE BEGIN PD */
#define DEBOUNCE_SAMPLES   20U    /* 20 x 1 ms = 20 ms debounce */
#define PWM_MAX            800U   /* TIM10 ARR + 1, 10 kHz at 168 MHz / 21 / 800 */
#define PWM_OFF            0U
#define PWM_ON             800U

#define BLINK_TOGGLE_MS    500U   /* steady 500 ms on / 500 ms off */
#define BREATH_INTERVAL_MS 5U     /* update CCR every 5 ms */
#define BREATH_STEP        4U     /* +/-4 per update, 0..800 in about 2 s */

/* KEY: PE0, pull-up, pressed = low */
#define KEY_PORT           KEY_GPIO_Port
#define KEY_PIN            KEY_Pin
#define KEY_IS_DOWN()      (HAL_GPIO_ReadPin(KEY_PORT, KEY_PIN) == GPIO_PIN_RESET)
/* USER CODE END PD */

/* Private macro -------------------------------------------------------------*/
/* USER CODE BEGIN PM */

/* USER CODE END PM */

/* Private variables ---------------------------------------------------------*/
/* USER CODE BEGIN PV */
volatile uint32_t app_ms = 0U;          /* TIM6 1 ms tick */

static volatile uint8_t key_edge = 0U;

static uint8_t  pwm_mode = 0U;          /* 0 steady, 1 blink, 2 breathe */
static uint8_t  key_held = 0U;
static uint8_t  key_armed = 0U;
static uint16_t debounce_cnt = 0U;
static uint32_t last_service_ms = 0U;

static uint8_t  blink_on = 1U;
static uint32_t last_blink_ms = 0U;

static uint16_t breath_ccr = 0U;
static int8_t   breath_dir = 1;
static uint32_t last_breath_ms = 0U;
/* USER CODE END PV */

/* Private function prototypes -----------------------------------------------*/
void SystemClock_Config(void);
/* USER CODE BEGIN PFP */
static uint8_t TakeKeyEdge(void);
static void KeyService(uint32_t now);
static void PwmApply(uint16_t ccr);
static void EnterMode(uint8_t mode, uint32_t now);
static void PwmProcess(uint32_t now);
/* USER CODE END PFP */

/* Private user code ---------------------------------------------------------*/
/* USER CODE BEGIN 0 */
static uint8_t TakeKeyEdge(void)
{
  uint32_t primask = __get_PRIMASK();
  uint8_t edge;

  __disable_irq();
  edge = key_edge;
  key_edge = 0U;
  __set_PRIMASK(primask);

  return edge;
}

static void PwmApply(uint16_t ccr)
{
  if (ccr > PWM_MAX)
  {
    ccr = PWM_MAX;
  }
  __HAL_TIM_SET_COMPARE(&htim10, TIM_CHANNEL_1, ccr);
}

/* Mode entry resets brightness/direction/timers so every switch starts from a
   defined state: steady = full on, blink = on, breathe = dark then brighten. */
static void EnterMode(uint8_t mode, uint32_t now)
{
  pwm_mode = mode;

  if (mode == 0U)
  {
    PwmApply(PWM_ON);
  }
  else if (mode == 1U)
  {
    blink_on = 1U;
    last_blink_ms = now;
    PwmApply(PWM_ON);
  }
  else
  {
    breath_ccr = 0U;
    breath_dir = 1;
    last_breath_ms = now;
    PwmApply(0U);
  }
}

static void KeyService(uint32_t now)
{
  if (key_held != 0U)
  {
    if (KEY_IS_DOWN())
    {
      debounce_cnt = 0U;
    }
    else if (++debounce_cnt >= DEBOUNCE_SAMPLES)
    {
      debounce_cnt = 0U;
      key_held = 0U;
      key_armed = 0U;
    }
    return;
  }

  if (key_armed == 0U)
  {
    return;
  }

  if (KEY_IS_DOWN())
  {
    if (++debounce_cnt >= DEBOUNCE_SAMPLES)
    {
      debounce_cnt = 0U;
      key_held = 1U;
      key_armed = 0U;

      EnterMode((uint8_t)((pwm_mode + 1U) % 3U), now);
    }
  }
  else
  {
    debounce_cnt = 0U;
  }
}

static void PwmProcess(uint32_t now)
{
  if (pwm_mode == 1U)
  {
    if ((uint32_t)(now - last_blink_ms) >= BLINK_TOGGLE_MS)
    {
      last_blink_ms += BLINK_TOGGLE_MS;
      blink_on = (blink_on == 0U) ? 1U : 0U;
      PwmApply((blink_on != 0U) ? PWM_ON : PWM_OFF);
    }
  }
  else if (pwm_mode == 2U)
  {
    if ((uint32_t)(now - last_breath_ms) >= BREATH_INTERVAL_MS)
    {
      last_breath_ms += BREATH_INTERVAL_MS;

      if (breath_dir > 0)
      {
        if (breath_ccr >= (PWM_MAX - BREATH_STEP))
        {
          breath_ccr = PWM_MAX;
          breath_dir = -1;
        }
        else
        {
          breath_ccr = (uint16_t)(breath_ccr + BREATH_STEP);
        }
      }
      else
      {
        if (breath_ccr <= BREATH_STEP)
        {
          breath_ccr = 0U;
          breath_dir = 1;
        }
        else
        {
          breath_ccr = (uint16_t)(breath_ccr - BREATH_STEP);
        }
      }

      PwmApply(breath_ccr);
    }
  }
}
/* USER CODE END 0 */

/**
  * @brief  The application entry point.
  * @retval int
  */
int main(void)
{
  /* USER CODE BEGIN 1 */

  /* USER CODE END 1 */

  HAL_Init();

  /* USER CODE BEGIN Init */

  /* USER CODE END Init */

  SystemClock_Config();

  /* USER CODE BEGIN SysInit */

  /* USER CODE END SysInit */

  MX_GPIO_Init();
  MX_TIM6_Init();
  MX_TIM10_Init();
  /* USER CODE BEGIN 2 */
  HAL_NVIC_SetPriority(EXTI0_IRQn, 0, 0);
  HAL_NVIC_EnableIRQ(EXTI0_IRQn);

  if (HAL_TIM_Base_Start_IT(&htim6) != HAL_OK)
  {
    Error_Handler();
  }
  if (HAL_TIM_PWM_Start(&htim10, TIM_CHANNEL_1) != HAL_OK)
  {
    Error_Handler();
  }

  EnterMode(0U, 0U);
  key_held = 0U;
  key_armed = 0U;
  debounce_cnt = 0U;
  last_service_ms = 0U;
  /* USER CODE END 2 */

  /* Infinite loop */
  /* USER CODE BEGIN WHILE */
  while (1)
  {
    /* USER CODE END WHILE */

    /* USER CODE BEGIN 3 */
    uint32_t now = app_ms;

    if ((TakeKeyEdge() != 0U) && (key_held == 0U))
    {
      key_armed = 1U;
      debounce_cnt = 0U;
    }

    if (now != last_service_ms)
    {
      last_service_ms = now;
      KeyService(now);
      PwmProcess(now);
    }
  }
  /* USER CODE END 3 */
}

/**
  * @brief System Clock Configuration
  * @retval None
  */
void SystemClock_Config(void)
{
  RCC_OscInitTypeDef RCC_OscInitStruct = {0};
  RCC_ClkInitTypeDef RCC_ClkInitStruct = {0};

  __HAL_RCC_PWR_CLK_ENABLE();
  __HAL_PWR_VOLTAGESCALING_CONFIG(PWR_REGULATOR_VOLTAGE_SCALE1);

  RCC_OscInitStruct.OscillatorType = RCC_OSCILLATORTYPE_HSE;
  RCC_OscInitStruct.HSEState = RCC_HSE_ON;
  RCC_OscInitStruct.PLL.PLLState = RCC_PLL_ON;
  RCC_OscInitStruct.PLL.PLLSource = RCC_PLLSOURCE_HSE;
  RCC_OscInitStruct.PLL.PLLM = 4;
  RCC_OscInitStruct.PLL.PLLN = 168;
  RCC_OscInitStruct.PLL.PLLP = RCC_PLLP_DIV2;
  RCC_OscInitStruct.PLL.PLLQ = 4;
  if (HAL_RCC_OscConfig(&RCC_OscInitStruct) != HAL_OK)
  {
    Error_Handler();
  }

  RCC_ClkInitStruct.ClockType = RCC_CLOCKTYPE_HCLK|RCC_CLOCKTYPE_SYSCLK
                              |RCC_CLOCKTYPE_PCLK1|RCC_CLOCKTYPE_PCLK2;
  RCC_ClkInitStruct.SYSCLKSource = RCC_SYSCLKSOURCE_PLLCLK;
  RCC_ClkInitStruct.AHBCLKDivider = RCC_SYSCLK_DIV1;
  RCC_ClkInitStruct.APB1CLKDivider = RCC_HCLK_DIV4;
  RCC_ClkInitStruct.APB2CLKDivider = RCC_HCLK_DIV2;

  if (HAL_RCC_ClockConfig(&RCC_ClkInitStruct, FLASH_LATENCY_5) != HAL_OK)
  {
    Error_Handler();
  }
}

/* USER CODE BEGIN 4 */
void HAL_GPIO_EXTI_Callback(uint16_t GPIO_Pin)
{
  if (GPIO_Pin == KEY_Pin)
  {
    key_edge = 1U;
  }
}

void HAL_TIM_PeriodElapsedCallback(TIM_HandleTypeDef *htim)
{
  if (htim->Instance == TIM6)
  {
    app_ms++;
  }
}
/* USER CODE END 4 */

/**
  * @brief  This function is executed in case of error occurrence.
  * @retval None
  */
void Error_Handler(void)
{
  /* USER CODE BEGIN Error_Handler_Debug */
  __disable_irq();
  while (1)
  {
  }
  /* USER CODE END Error_Handler_Debug */
}

#ifdef  USE_FULL_ASSERT
void assert_failed(uint8_t *file, uint32_t line)
{
  /* USER CODE BEGIN 6 */
  /* USER CODE END 6 */
}
#endif /* USE_FULL_ASSERT */
