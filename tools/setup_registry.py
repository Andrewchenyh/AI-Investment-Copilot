from tools.basic_market_tools import (
    CurrentPriceInput,
    CurrentPriceOutput,
    HistoricalVolatilityInput,
    HistoricalVolatilityOutput,
    get_current_price_tool,
    get_historical_volatility_tool,
)

from tools.technical_analysis_tools import (
    TechnicalAnalysisInput,
    TechnicalAnalysisOutput,
    analyze_technical_indicators_tool,
)

from tools.options_tools import (
    CashSecuredPutInput,
    CashSecuredPutOutput,
    OptionsChainInput,
    OptionsChainOutput,
    analyze_cash_secured_put_tool,
    get_options_chain_tool,
)

from tools.registry import RegisteredTool, ToolRegistry


def build_tool_registry() -> ToolRegistry:
    registry = ToolRegistry()

    registry.register(
        RegisteredTool(
            name="analyze_technical_indicators",
            description="Compute the latest daily technical-indicator snapshot for a "
            "stock using SMA, EMA, RSI, MACD, and Bollinger Bands.",
            input_model=TechnicalAnalysisInput,
            output_model=TechnicalAnalysisOutput,
            func=analyze_technical_indicators_tool,
        )
    )

    registry.register(
        RegisteredTool(
            name="get_current_price",
            description=(
                "Fetch the most recent available daily closing price for a "
                "ticker, including its effective date."
            ),
            input_model=CurrentPriceInput,
            output_model=CurrentPriceOutput,
            func=get_current_price_tool,
        )
    )

    registry.register(
        RegisteredTool(
            name="get_historical_volatility",
            description=(
                "Compute annualized realized volatility from recent daily "
                "closing prices."
            ),
            input_model=HistoricalVolatilityInput,
            output_model=HistoricalVolatilityOutput,
            func=get_historical_volatility_tool,
        )
    )

    registry.register(
        RegisteredTool(
            name="get_options_chain",
            description=(
                "Fetch a sample of option contracts with quotes and liquidity. "
                "When both target_strike and reference_price are omitted, "
                "the tool fetches the latest close to rank strikes."
            ),
            input_model=OptionsChainInput,
            output_model=OptionsChainOutput,
            func=get_options_chain_tool,
        )
    )

    registry.register(
        RegisteredTool(
            name="analyze_cash_secured_put",
            description=(
                "Analyze a short cash-secured put for a strike and expiration. "
                "The payoff analysis includes the latest closing price."
            ),
            input_model=CashSecuredPutInput,
            output_model=CashSecuredPutOutput,
            func=analyze_cash_secured_put_tool,
        )
    )

    return registry
