import asyncio
from shared.config import cfg
from agents import orchestrator_agent
from services.trade.engine import Engine

async def test_vote_threshold():
    print("Testing deterministic vote threshold...")
    # Should be FLAT because score < 0.25 (was previously LONG)
    agents = {
        "sentiment": {"signal": 0.5, "confidence": 0.8},
        "technical": {"signal": 0.1, "confidence": 0.7},
        "ml": {"signal": 0.0, "confidence": 0.5},
    }
    decision = orchestrator_agent.deterministic_vote(agents)
    print(f"Vote output: {decision}")
    assert decision["signal"] == "FLAT", "Failed: Vote threshold not respected"

async def test_confidence_floor():
    print("Testing confidence floor...")
    # High score but very low confidence
    agents = {
        "sentiment": {"signal": 0.9, "confidence": 0.2},
        "technical": {"signal": 0.8, "confidence": 0.1},
        "ml": {"signal": 0.7, "confidence": 0.2},
    }
    decision = orchestrator_agent.deterministic_vote(agents)
    print(f"Confidence floor output: {decision}")
    assert decision["signal"] == "FLAT", "Failed: Confidence floor not respected"

async def main():
    await test_vote_threshold()
    await test_confidence_floor()
    print("✅ All tests passed!")

if __name__ == "__main__":
    asyncio.run(main())
