#ifndef FinalStateRecorder_h
#define FinalStateRecorder_h 1

#include "marlin/Processor.h"
#include "lcio.h"
#include <string>
#include "IMPL/LCCollectionVec.h"
#include <fstream>
#include <TFile.h>
#include <TTree.h>
#include <vector>
#include "nlohmann/json.hpp"
#include "FinalStateResolver.h"
#include "TLorentzVector.h"
#include <sstream>

class TFile;
class TTree;

using namespace lcio;
using namespace marlin;
using jsonf = nlohmann::json;

struct POLARIZATION_CODES {
	enum Values: unsigned short {
		EL_PL = 0,
		EL_PR = 1,
		ER_PL = 2,
		ER_PR = 3,
		NOPOL = 4
	};
};

struct ERROR_CODES {
	enum Values: int {
		UNINITIALIZED = -1,
		OK = 0,
		COLLECTION_NOT_FOUND = 6001,
		PROCESS_NOT_FOUND = 6002,
		UNKNOWN_ERROR = 6003,
		UNALLOWED_VALUES = 6004,
		PROCESS_MISMATCH = 6005
	};
};


class FinalStateRecorder : public Processor
{
	private:
		void register_process(FinalStateResolver* resolver) { std::cerr << "Registered process " << resolver->get_process_name() << std::endl;  m_resolvers[resolver->get_process_name()] = resolver;  };
		std::map<std::string, FinalStateResolver*> m_resolvers{};

		float m_beam_pol1{};
		float m_beam_pol2{};
		float m_cross_section{};
		float m_cross_section_err{};
		float m_event_weight{};
		int m_process_id{};
		std::time_t m_t_start{};

		// filter mechanism
		std::vector<std::pair<int*, int>> construct_filter_lookup(std::vector<std::string> filter);
		std::vector<std::pair<int*, int>> m_filter_lookup{};
		std::vector<std::string> m_filter_quantities{};
		std::vector<int> m_filter_operators{}; // 0,1,2,3,4 for "=", "<", ">", "<=", ">="
		std::vector<std::string> m_filter_operator_names{}; // any of "=", "<", ">", "<=", ">=" for all selected filters
		bool process_filter();
		bool m_passed_filter{};

	public:

		virtual Processor*  newProcessor()
		{
			return new FinalStateRecorder;
		}
		FinalStateRecorder();
		virtual ~FinalStateRecorder() {
			for (auto& resolver: m_resolvers) {
				if (resolver.second != nullptr)
					delete resolver.second;
			}
		};
		FinalStateRecorder(const FinalStateRecorder&) = delete;
		FinalStateRecorder& operator=(const FinalStateRecorder&) = delete;

		virtual void init();
		virtual void clear();
		virtual void processRunHeader( LCRunHeader*  /*run*/);
		virtual void processEvent( EVENT::LCEvent *pLCEvent );
		virtual void check();
		virtual void end();
		
	 protected:
		
		/**
		 * Add the expected output collections
		 */
		
		/** Input collection name.
		 */
		std::string m_mcParticleCollection{};
		std::string m_outputJsonFile{};
		std::string m_outputRootFile{};
		std::string m_forceProcess{};
		std::vector<std::string> m_eventFilter{};
		bool m_multiProcess{};
		bool m_writeAll{};
		bool m_setReturnValues{};

		int m_n_run;
		int m_n_evt = 0;
		int m_n_evt_sum = 0;
		int m_error_code;

		// control flow
		bool m_throwOnBadEvent{};
		bool m_isGoodEvent{};

		// data structures
		
		std::vector<int> m_final_states{};
		std::vector<std::vector<int>> m_color_flow{};

		std::map<int, int> m_final_state_counts {
			{ 1, 0 }, // d
			{ 2, 0 }, // u
			{ 3, 0 }, // s
			{ 4, 0 }, // c
			{ 5, 0 }, // b
			{ 6, 0 }, // t
			{ 11, 0 }, // e
			{ 12, 0 }, // ve
			{ 13, 0 }, // μ
			{ 14, 0 }, // vμ
			{ 15, 0 }, // tau
			{ 16, 0 }, // vtau
			{ 21, 0 }, // g
			{ 22, 0 }, // γ
			{ 23, 0 }, // Z
			{ 24, 0 }, // W
			{ 25, 0 } // h
		};

		std::map<int, int> m_final_state_counts_signed {
			{ 1, 0 }, // d
			{ 2, 0 }, // u
			{ 3, 0 }, // s
			{ 4, 0 }, // c
			{ 5, 0 }, // b
			{ 6, 0 }, // t
			{ 11, 0 }, // e
			{ 12, 0 }, // ve
			{ 13, 0 }, // μ
			{ 14, 0 }, // vμ
			{ 15, 0 }, // tau
			{ 16, 0 }, // vtau
			{ 24, 0 }, // W

			{ -1, 0 }, // dbar
			{ -2, 0 }, // ubar
			{ -3, 0 }, // sbar
			{ -4, 0 }, // cbar
			{ -5, 0 }, // bbar
			{ -6, 0 }, // tbar
			{ -11, 0 }, // e+
			{ -12, 0 }, // vebar
			{ -13, 0 }, // μ+
			{ -14, 0 }, // vμbar
			{ -15, 0 }, // tau+
			{ -16, 0 }, // vtaubar
			{ -24, 0 }, // W+

			{ 21, 0 }, // g
			{ 22, 0 }, // γ
			{ 23, 0 }, // Z
			{ 25, 0 } // h
		};

		std::vector<int> m_higgs_final_states{};
		std::map<int, int> m_higgs_final_state_counts {
			{ 1, 0 }, // d
			{ 2, 0 }, // u
			{ 3, 0 }, // s
			{ 4, 0 }, // c
			{ 5, 0 }, // b
			{ 6, 0 }, // t
			{ 11, 0 }, // e
			{ 12, 0 }, // ve
			{ 13, 0 }, // μ
			{ 14, 0 }, // vμ
			{ 15, 0 }, // tau
			{ 16, 0 }, // vtau
			{ 21, 0 }, // g
			{ 22, 0 }, // γ
			{ 23, 0 }, // Z
			{ 24, 0 }, // W
			{ 25, 0 } // h
		};

		std::map<int, int> m_higgs_final_state_counts_signed {
			{ 1, 0 }, // d
			{ 2, 0 }, // u
			{ 3, 0 }, // s
			{ 4, 0 }, // c
			{ 5, 0 }, // b
			{ 6, 0 }, // t
			{ 11, 0 }, // e
			{ 12, 0 }, // ve
			{ 13, 0 }, // μ
			{ 14, 0 }, // vμ
			{ 15, 0 }, // tau
			{ 16, 0 }, // vtau
			{ 24, 0 }, // W

			{ -1, 0 }, // dbar
			{ -2, 0 }, // ubar
			{ -3, 0 }, // sbar
			{ -4, 0 }, // cbar
			{ -5, 0 }, // bbar
			{ -6, 0 }, // tbar
			{ -11, 0 }, // e+
			{ -12, 0 }, // vebar
			{ -13, 0 }, // μ+
			{ -14, 0 }, // vμbar
			{ -15, 0 }, // tau+
			{ -16, 0 }, // vtaubar
			{ -24, 0 }, // W+

			{ 21, 0 }, // g
			{ 22, 0 }, // γ
			{ 23, 0 }, // Z
			{ 25, 0 } // h
		};

		int m_process{};
		std::string m_process_name{};
		std::vector<int> m_hard_fs_indices{};

		unsigned short m_polarization_code{};
		int m_event_category{};
		int m_event_category_zhh{};
		int m_n_fermion{};
		int m_n_higgs{};
		int m_n_b_from_higgs{};
		int m_n_c_from_higgs{};

		// Output ROOT file
		bool m_write_ttree{};
		TFile *m_pTFile{};
		TTree *m_pTTree = new TTree("FinalStates", "FinalStates");

		// Output JSON file
		jsonf m_jsonFile{};
};

#endif
