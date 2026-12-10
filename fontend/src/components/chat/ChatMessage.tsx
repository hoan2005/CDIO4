import type { AnswerValidation, Message } from '@/types'
import ReactMarkdown from 'react-markdown'
import remarkMath from 'remark-math'
import remarkGfm from 'remark-gfm'
import rehypeKatex from 'rehype-katex'
import 'katex/dist/katex.min.css'
import AnswerCanvasContext from './AnswerCanvasContext'
import AttachmentPreview from './AttachmentPreview'

import { formatChatMathMarkdown } from '@/utils/chatMathMarkdown'

const modelStageLabels = {
  image: 'Đọc ảnh',
  audio: 'Chép ghi âm',
  classify: 'Nhận diện dạng bài',
  plan: 'Lập kế hoạch',
  check: 'Kiểm tra ràng buộc',
  repair: 'Sửa tọa độ',
  math: 'Soạn lời giải',
  explain: 'Soạn lời giải theo hình',
  answer_review: 'Rà soát lời giải',
}

const reviewCriterionLabels = {
  final_formula: 'Công thức và kết quả cuối',
  expansion: 'Khai triển và biến đổi',
  substitution: 'Thay số',
  units: 'Đơn vị',
  figure_consistency: 'Đối chiếu với hình',
}

const reviewStatusLabels = {
  passed: 'Đạt',
  failed: 'Cần sửa',
  unchecked: 'Chưa xác nhận',
  not_applicable: 'Không áp dụng',
}

interface ChatMessageProps {
  message: Message
}

export default function ChatMessage({
  message,
}: ChatMessageProps) {
  const isUser = message.role === 'user'

  return (
    <div
      style={{
        display: 'flex',
        justifyContent: isUser
          ? 'flex-end'
          : 'flex-start',
        alignItems: 'flex-start',
        gap: '9px',
        marginBottom: '16px',
      }}
    >
      {/* ======================================================
          AVATAR CỦA AI
      ====================================================== */}

      {!isUser && (
        <div
          style={{
            flexShrink: 0,
            width: '34px',
            height: '34px',
            marginTop: '2px',
            borderRadius: '10px',
            background: '#EEF2FF',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            fontSize: '17px',
          }}
        >
          🤖
        </div>
      )}

      {/* ======================================================
          MESSAGE CONTENT
      ====================================================== */}

      <div
        style={{
          // Cho AI rộng hơn để các bước toán dễ đọc.
          // Tin nhắn của người dùng vẫn giữ kích thước gọn hơn.
          maxWidth: isUser ? '78%' : '94%',
          minWidth: 0,
        }}
      >
        {/* Tên người gửi */}

        <div
          style={{
            marginBottom: '5px',
            paddingLeft: isUser ? '0' : '3px',
            paddingRight: isUser ? '3px' : '0',
            textAlign: isUser ? 'right' : 'left',
            fontSize: '11px',
            fontWeight: 600,
            color: '#64748B',
          }}
        >
          {isUser ? 'Bạn' : 'Trợ lý học tập AI'}
        </div>

        {/* ====================================================
            NỘI DUNG MESSAGE
        ==================================================== */}

        <div
          style={{
            padding: '11px 14px',
            borderRadius: isUser
              ? '16px 16px 4px 16px'
              : '16px 16px 16px 4px',

            background: isUser
              ? '#4F46E5'
              : '#FFFFFF',

            color: isUser
              ? '#FFFFFF'
              : '#334155',

            border: isUser
              ? 'none'
              : '1px solid #E2E8F0',

            boxShadow: isUser
              ? '0 2px 6px rgba(79, 70, 229, 0.18)'
              : '0 2px 6px rgba(15, 23, 42, 0.04)',

            wordBreak: 'break-word',
            fontSize: '14px',
            lineHeight: 1.7,
          }}
        >
          {message.isLoading ? (
            <div role="status">
              {message.llm_progress ? (
                <div>
                  {modelStageLabels[message.llm_progress.stage]} · {message.llm_progress.provider} ·{' '}
                  {message.llm_progress.model} · Lần {message.llm_progress.attempt}/{message.llm_progress.limit}
                </div>
              ) : <div>Đang tiếp nhận câu hỏi</div>}
              <LoadingDots />
            </div>
          ) : (
            <div className="chat-markdown">
              {message.attachments?.image && <AttachmentPreview blob={message.attachments.image} kind="image" />}
              {message.attachments?.audio && <AttachmentPreview blob={message.attachments.audio} kind="audio" />}
              <ReactMarkdown
                remarkPlugins={[remarkMath, remarkGfm]}
                rehypePlugins={[rehypeKatex]}
              >
                {formatChatMathMarkdown(message.content, !isUser)}
              </ReactMarkdown>
              {message.canvasContext && <AnswerCanvasContext context={message.canvasContext} />}
              {message.answer_validation && (
                <ValidationSummary report={message.answer_validation} />
              )}
              {!!message.verified_geometry?.length && (
                <section style={{ fontSize: 13 }} aria-label="Kiểm định hình vẽ">
                  <p><strong>Ràng buộc hình vẽ đã kiểm định</strong></p>
                  <ul>{message.verified_geometry.map(label => <li key={label}>{label}</li>)}</ul>
                </section>
              )}
              {message.llm_models && message.llm_models.length > 0 && (
                <ul style={{ color: '#64748B', fontSize: '12px', listStyle: 'none', padding: 0 }}>
                  {message.llm_models.map(({ stage, provider, model }) => (
                    <li key={`${stage}/${provider}/${model}`}>
                      {modelStageLabels[stage]} · {provider} · {model}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
      </div>

      {/* ======================================================
          AVATAR CỦA NGƯỜI DÙNG
      ====================================================== */}

      {isUser && (
        <div
          style={{
            flexShrink: 0,
            width: '34px',
            height: '34px',
            marginTop: '2px',
            borderRadius: '10px',
            background: '#E0F2FE',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            fontSize: '17px',
          }}
        >
          👨‍🎓
        </div>
      )}

      {/* ======================================================
          MARKDOWN STYLE
      ====================================================== */}

      <style>
        {`
          .chat-markdown {
            width: 100%;
            min-width: 0;
          }

          /* Bảng Markdown (GFM): áp dụng cho mọi bảng, không phụ thuộc số cột/hàng. */
          .chat-markdown table {
            display: block;
            width: max-content;
            min-width: 100%;
            max-width: 100%;
            overflow-x: auto;
            border-collapse: collapse;
            border-spacing: 0;
            margin: 12px 0 16px;
            font-size: 14px;
            line-height: 1.5;
            -webkit-overflow-scrolling: touch;
          }

          .chat-markdown thead {
            background: rgba(148, 163, 184, 0.14);
          }

          .chat-markdown th,
          .chat-markdown td {
            border: 1px solid #CBD5E1;
            padding: 8px 12px;
            text-align: left;
            vertical-align: middle;
            min-width: 44px;
            white-space: normal;
          }

          .chat-markdown th {
            font-weight: 700;
          }

          .chat-markdown tr:nth-child(even) td {
            background: rgba(148, 163, 184, 0.07);
          }

          /* Tránh công thức trong ô bảng làm bảng bị ép nhỏ hoặc tràn khung. */
          .chat-markdown th .katex,
          .chat-markdown td .katex {
            white-space: nowrap;
          }

          /* Đoạn văn */

          .chat-markdown p {
            margin: 0 0 10px 0;

            /* Giữ các dòng mà LLM trả về.
               Ví dụ:
               2x = 8
               => x = 4
               sẽ không bị dồn thành một dòng. */
            white-space: pre-wrap;
          }

          .chat-markdown p:last-child {
            margin-bottom: 0;
          }

          /* Tiêu đề */

          .chat-markdown h1,
          .chat-markdown h2,
          .chat-markdown h3,
          .chat-markdown h4 {
            margin-top: 14px;
            margin-bottom: 8px;
            font-weight: 700;
            color: #1E293B;
          }

          .chat-markdown h1 {
            font-size: 20px;
          }

          .chat-markdown h2 {
            font-size: 18px;
          }

          .chat-markdown h3 {
            font-size: 16px;
          }

          .chat-markdown h4 {
            font-size: 15px;
          }

          /* Danh sách */

          .chat-markdown ul,
          .chat-markdown ol {
            margin-top: 6px;
            margin-bottom: 10px;
            padding-left: 22px;
          }

          .chat-markdown li {
            margin-bottom: 5px;
          }

          /* In đậm */

          .chat-markdown strong {
            font-weight: 700;
            color: inherit;
          }

          /* Code inline */

          .chat-markdown code {
            padding: 2px 5px;
            border-radius: 5px;
            background: #F1F5F9;
            color: #334155;
            font-size: 13px;
            font-family: Consolas, Monaco, monospace;
          }

          /* Code block */

          .chat-markdown pre {
            margin: 10px 0;
            padding: 12px;
            overflow-x: auto;
            border-radius: 8px;
            background: #F1F5F9;
          }

          .chat-markdown pre code {
            padding: 0;
            background: transparent;
          }

          /* Đường kẻ */

          .chat-markdown hr {
            margin: 14px 0;
            border: none;
            border-top: 1px solid #E2E8F0;
          }

          /* Link */

          .chat-markdown a {
            color: #4F46E5;
            text-decoration: underline;
          }

          /* Blockquote */

          .chat-markdown blockquote {
            margin: 10px 0;
            padding: 8px 12px;
            border-left: 4px solid #CBD5E1;
            background: #F8FAFC;
          }

          /* Công thức LaTeX */

          .chat-markdown .katex-display {
            display: block;
            width: 100%;
            box-sizing: border-box;
            margin: 14px 0;
            padding: 2px 0;

            /* Công thức dài không bị bẻ vụn giữa các ký hiệu.
               Nếu quá dài, người dùng có thể cuộn ngang. */
            overflow-x: auto;
            overflow-y: hidden;
            white-space: nowrap;
            text-align: left;
          }

          .chat-markdown .katex-mathml {
            user-select: none;
          }

          .chat-markdown .katex {
            font-size: 1.05em;
            white-space: nowrap;
          }

          /* Khoảng cách rõ ràng giữa từng bước biến đổi. */
          .chat-markdown .katex-display + .katex-display {
            margin-top: 18px;
          }
        `}
      </style>
    </div>
  )
}


function ValidationSummary({ report }: { report: AnswerValidation }) {
  const verified = report.checks.filter(check => check.status === 'verified')
  const unchecked = report.checks.filter(check => check.status === 'unchecked')
  const review = report.review?.filter(item => item.status !== 'not_applicable') ?? []
  let summary = ''
  if (report.status === 'failed') {
    summary = 'Lời giải chưa vượt qua kiểm định'
  } else if (report.ratio !== null) {
    const percent = new Intl.NumberFormat('vi-VN', {
      style: 'percent',
      maximumFractionDigits: 1,
    }).format(report.ratio)
    summary = `Backend kiểm định đạt ${report.passed}/${report.total} mục (${percent})`
  } else if (report.status === 'not_required') {
    summary = 'Câu trả lời này không cần kiểm định tính toán'
  } else if (report.status === 'partial' && review.length === 0) {
    summary = 'Chưa đủ dữ liệu để kiểm định lời giải bằng Python'
  } else if (report.status === 'unavailable') {
    summary = 'Chưa có kết quả kiểm định lời giải'
  }

  return (
    <section aria-label="Kiểm định lời giải" style={{ marginTop: '12px', fontSize: '13px' }}>
      {summary && <p><strong>{summary}</strong></p>}
      {verified.length > 0 && (
        <ul>
          {verified.map(({ label, claim }, index) => (
            <li key={index}>
              {label && <strong>{label}</strong>}
              <ReactMarkdown remarkPlugins={[remarkMath]} rehypePlugins={[rehypeKatex]}>
                {formatChatMathMarkdown(claim)}
              </ReactMarkdown>
            </li>
          ))}
        </ul>
      )}
      {unchecked.length > 0 && (
        <>
          <p>Các mục sau chưa được backend kiểm định.</p>
          <ul>
            {unchecked.map(({ claim, type, proposed_claim, reason }, index) => {
              const statement = claim || proposed_claim
              return (
                <li key={index}>
                  {type && <p>Loại kiểm định <code>{type}</code></p>}
                  {proposed_claim && <p>Mệnh đề LLM đề xuất</p>}
                  {statement && (
                    <ReactMarkdown remarkPlugins={[remarkMath]} rehypePlugins={[rehypeKatex]}>
                      {formatChatMathMarkdown(statement)}
                    </ReactMarkdown>
                  )}
                  <p>{reason}</p>
                </li>
              )
            })}
          </ul>
        </>
      )}
      {review.length > 0 && (
        <details>
          <summary>Rà soát lời giải bằng AI</summary>
          <ul>
            {review.map(({ criterion, status, reason }) => (
              <li key={criterion}>
                <strong>{reviewCriterionLabels[criterion]} · {reviewStatusLabels[status]}</strong>
                <p>{reason}</p>
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  )
}


// ============================================================
// LOADING DOTS
// ============================================================

function LoadingDots() {
  return (
    <>
      <style>
        {`
          @keyframes chat-loading-dot {
            0%, 60%, 100% {
              opacity: 0.25;
              transform: translateY(0);
            }

            30% {
              opacity: 1;
              transform: translateY(-3px);
            }
          }

          .chat-loading-dot {
            display: inline-block;
            animation: chat-loading-dot 1.2s infinite;
            font-size: 18px;
            line-height: 1;
            font-weight: 700;
          }

          .chat-loading-dot:nth-child(2) {
            animation-delay: 0.15s;
          }

          .chat-loading-dot:nth-child(3) {
            animation-delay: 0.3s;
          }
        `}
      </style>

      <span className="chat-loading-dot">
        .
      </span>

      <span className="chat-loading-dot">
        .
      </span>

      <span className="chat-loading-dot">
        .
      </span>
    </>
  )
}
