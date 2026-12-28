// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

import "@openzeppelin/contracts/token/ERC20/ERC20.sol";
import "@openzeppelin/contracts/access/Ownable.sol";

/**
 * @title MockUSDC
 * @notice 6-decimal ERC-20 stablecoin for LedgerPulse cross-border settlement simulations.
 *         Includes a public testnet faucet so demos and agents can mint test liquidity.
 */
contract MockUSDC is ERC20, Ownable {
    uint256 public constant FAUCET_LIMIT = 1_000_000 * 10 ** 6;

    constructor(address initialOwner) ERC20("Mock USD Coin", "USDC") Ownable(initialOwner) {}

    function decimals() public pure override returns (uint8) {
        return 6;
    }

    function mint(address to, uint256 amount) external onlyOwner {
        _mint(to, amount);
    }

    function faucet(address to, uint256 amount) external {
        require(amount <= FAUCET_LIMIT, "Faucet single-request cap exceeded");
        _mint(to, amount);
    }
}
