// Native, deterministic policy for handing one two-defect job between local
// models. AFS verifies artifact hashes before passing the receipt chain here.
#include <cstddef>
#include <iostream>
#include <sstream>
#include <string>
#include <string_view>
#include <unordered_set>

namespace afs::team {
namespace {

enum class Stage { kLocate, kRepair, kRecover, kReview, kClose };

struct Assignment {
  std::string_view stage;
  std::string_view actor;
  int max_calls;
};

enum class RepairLead { kGemma, kDevstral };

Assignment GetAssignment(Stage stage, RepairLead lead) {
  const bool devstral_first = lead == RepairLead::kDevstral;
  switch (stage) {
    case Stage::kLocate:
      return {"locate", "devstral", 2};
    case Stage::kRepair:
      return {"repair", devstral_first ? "devstral" : "gemma12", 4};
    case Stage::kRecover:
      return {"recover", devstral_first ? "gemma12" : "devstral", 4};
    case Stage::kReview:
      return {"review", "granite", 2};
    case Stage::kClose:
      return {"close", "owner", 0};
  }
  return {};
}

bool IsDigest(std::string_view text) {
  return text.size() == 64 &&
         text.find_first_not_of("0123456789abcdef") == std::string_view::npos;
}

struct Receipt {
  std::string stage;
  std::string actor;
  std::string parent;
  std::string digest;
  int before = 0;
  int after = 0;
  int calls = 0;
};

bool ParseReceipt(const std::string& line, Receipt* receipt) {
  std::istringstream fields(line);
  std::string extra;
  return (fields >> receipt->stage >> receipt->actor >> receipt->parent >>
          receipt->digest >> receipt->before >> receipt->after >>
          receipt->calls) &&
         !(fields >> extra);
}

// Each bit names a specific original failing test. Counting failures alone
// would allow a broken edit to exchange a fixed behavior for a regression.
class HandoffChain {
 public:
  HandoffChain(const std::string& packet, RepairLead lead)
      : lead_(lead), tip_(packet), visited_{packet} {}

  Assignment NextAssignment() const { return GetAssignment(stage_, lead_); }

  bool Append(const Receipt& receipt) {
    const Assignment expected = NextAssignment();
    if (stage_ == Stage::kClose || receipt.stage != expected.stage ||
        receipt.actor != expected.actor || receipt.parent != tip_ ||
        !IsDigest(receipt.digest) || visited_.count(receipt.digest) != 0 ||
        receipt.calls < 1 || receipt.calls > expected.max_calls ||
        receipt.before != failures_ || receipt.after < 0 ||
        (receipt.after & failures_) != receipt.after) {
      return false;
    }
    if ((stage_ == Stage::kLocate || stage_ == Stage::kReview) &&
        failures_ != receipt.after) {
      return false;
    }

    failures_ = receipt.after;
    tip_ = receipt.digest;
    visited_.insert(tip_);
    switch (stage_) {
      case Stage::kLocate:
        stage_ = Stage::kRepair;
        break;
      case Stage::kRepair:
        stage_ = failures_ == 0 ? Stage::kReview : Stage::kRecover;
        break;
      case Stage::kRecover:
        stage_ = Stage::kReview;
        break;
      case Stage::kReview:
        stage_ = Stage::kClose;
        break;
      case Stage::kClose:
        return false;
    }
    return true;
  }

 private:
  const RepairLead lead_;
  Stage stage_ = Stage::kLocate;
  int failures_ = 3;
  std::string tip_;
  std::unordered_set<std::string> visited_;
};

}  // namespace

int CheckHandoffs(std::istream& input, std::ostream& output) {
  std::string line;
  if (!std::getline(input, line) || !IsDigest(line)) {
    return 1;
  }
  const std::string packet = line;
  if (!std::getline(input, line) || (line != "devstral" && line != "gemma12")) {
    return 1;
  }
  HandoffChain chain(
      packet, line == "devstral" ? RepairLead::kDevstral : RepairLead::kGemma);
  while (std::getline(input, line)) {
    Receipt receipt;
    if (line.size() > 192 || !ParseReceipt(line, &receipt) ||
        !chain.Append(receipt)) {
      return 1;
    }
  }
  if (!input.eof()) {
    return 1;
  }
  const Assignment next = chain.NextAssignment();
  output << next.stage << ' ' << next.actor << '\n';
  return output ? 0 : 1;
}
}  // namespace afs::team

int main() { return afs::team::CheckHandoffs(std::cin, std::cout); }
