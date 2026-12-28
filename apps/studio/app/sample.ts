import type { Note, Question } from "./questions";

// FE 모의 실행에서만 쓰는 예시. 실제 내용은 AI가 보낸다.
export const NOTES: Note[] = [
  {
    id: "photo",
    title: "공개하기 전에 사진 2장을 바꿔 주세요",
    detail: "주제와 다른 예비 사진이에요.",
    required: true,
  },
  {
    id: "sample",
    title: "예시로 채운 곳",
    detail:
      "숫자 카드, 로고, 수업 목록, 후기예요. 실제 내용을 알려 주시면 바꾸고, 필요 없으면 ‘후기 빼줘’처럼 말해 주세요.",
    required: false,
  },
  {
    id: "guess",
    title: "AI가 채운 배우는 내용",
    detail:
      "실제 수업과 다르면 알려 주세요. 변수와 자료형, 조건문, 반복문, 첫 프로그램 만들기",
    required: false,
  },
  {
    id: "stock",
    title: "예비 사진 6장",
    detail: "실제 사진을 올리고 바꿔 달라고 하면 그 사진으로 바꿔요.",
    required: false,
  },
];
export const QUESTIONS: Question[] = [
  {
    id: "photos",
    label: "사진",
    text: "수업 사진이 있나요? 올려 주시면 페이지에 넣어요.",
    type: "photo",
  },
  {
    id: "steps",
    label: "수업 순서",
    text: "수업에서 무엇을 어떤 순서로 배우나요?",
    example: "변수 배우기, 조건문 배우기, 계산기 만들기",
    type: "text",
  },
  {
    id: "reviews",
    label: "후기",
    text: "실제로 받은 후기가 있나요? 이름, 별점, 후기를 받은 그대로 붙여 주세요.",
    example: "이지은, 5점: 처음인데도 끝까지 만들 수 있었어요",
    type: "text",
  },
];
