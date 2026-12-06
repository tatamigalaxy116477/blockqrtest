// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

/// @title DocumentRegistry
/// @notice Stores SHA-256 fingerprints of issued academic documents.
///         Only the registrar's wallet (the deployer) can register hashes,
///         so nobody else can "legitimize" a forged file.
contract DocumentRegistry {
    address public owner;

    struct Record {
        uint256 timestamp; // 0 means "not registered"
        address issuer;
    }

    mapping(bytes32 => Record) private records;

    event DocumentRegistered(
        bytes32 indexed docHash,
        address indexed issuer,
        uint256 timestamp
    );

    modifier onlyOwner() {
        require(msg.sender == owner, "Only the registrar wallet can register");
        _;
    }

    constructor() {
        owner = msg.sender;
    }

    function register(bytes32 docHash) external onlyOwner {
        require(records[docHash].timestamp == 0, "Already registered");
        records[docHash] = Record(block.timestamp, msg.sender);
        emit DocumentRegistered(docHash, msg.sender, block.timestamp);
    }

    function lookup(bytes32 docHash)
        external
        view
        returns (bool exists, uint256 timestamp, address issuer)
    {
        Record memory r = records[docHash];
        return (r.timestamp != 0, r.timestamp, r.issuer);
    }
}
